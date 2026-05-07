"""Récupération des cours via yfinance, avec conversion en EUR et cache.

Yahoo Finance retourne les cours dans la devise de cotation native (USD pour
Tesla, EUR pour LVMH, GBP pour les ADR LSE...). Pour avoir un dashboard
homogène en EUR, on convertit via les paires FX historiques.

Le cache Streamlit (TTL 1h) évite de re-télécharger sur chaque interaction.
"""

from datetime import date, timedelta
import pandas as pd
import streamlit as st
import yfinance as yf

# Mapping suffixe Yahoo Finance -> devise de cotation
SUFFIX_TO_CURRENCY = {
    "PA": "EUR",  # Paris
    "AS": "EUR",  # Amsterdam
    "DE": "EUR",  # Xetra
    "MI": "EUR",  # Milan
    "MC": "EUR",  # Madrid
    "BR": "EUR",  # Bruxelles
    "L":  "GBP",  # Londres (généralement)
    "T":  "JPY",  # Tokyo
}

# Tickers où la règle du suffixe ne marche pas (ex: ETF UCITS share class USD sur LSE)
TICKER_CURRENCY_OVERRIDE = {
    "NATO.L": "USD",
    "DFNG.L": "USD",
}


def ticker_currency(ticker: str) -> str:
    """Devise de cotation native d'un ticker Yahoo Finance."""
    if ticker in TICKER_CURRENCY_OVERRIDE:
        return TICKER_CURRENCY_OVERRIDE[ticker]
    if "." not in ticker:
        return "USD"
    suffix = ticker.split(".")[-1]
    return SUFFIX_TO_CURRENCY.get(suffix, "USD")


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_native(ticker: str, start: date, end: date) -> pd.DataFrame:
    """Cours bruts en devise native, indexés par date sans timezone."""
    if start > end:
        return pd.DataFrame(columns=["Close"])

    end_inclusive = end + timedelta(days=1)
    try:
        hist = yf.Ticker(ticker).history(
            start=start, end=end_inclusive, auto_adjust=False
        )
    except Exception:
        return pd.DataFrame(columns=["Close"])

    if hist.empty:
        return pd.DataFrame(columns=["Close"])

    if "Close" not in hist.columns:
        return pd.DataFrame(columns=["Close"])

    hist = hist[["Close"]].dropna().copy()
    if hist.empty:
        return pd.DataFrame(columns=["Close"])

    hist.index = hist.index.tz_localize(None)
    return hist


def fetch_history_eur(ticker: str, start: date, end: date) -> pd.DataFrame:
    """Cours convertis en EUR via les taux FX historiques.

    Si le ticker est déjà coté en EUR, retourne tel quel. Sinon, divise par
    le taux EUR/devise (ex: USD price / (USD per EUR) = EUR price).
    """
    currency = ticker_currency(ticker)
    hist = _fetch_native(ticker, start, end)
    if hist.empty or currency == "EUR":
        return hist
    fx = _fetch_native(f"EUR{currency}=X", start, end)
    if fx.empty:
        return hist  # fallback: cours natif (l'app affichera un avertissement)
    fx = fx.rename(columns={"Close": "fx"})
    merged = hist.join(fx, how="inner")
    merged["Close"] = merged["Close"] / merged["fx"]
    return merged[["Close"]]


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_yearly_index_returns(ticker: str, years: tuple[int, ...]) -> pd.DataFrame:
    """Rendement annuel d'un indice (en %) pour chaque année demandée.

    Pour l'année en cours (incomplète), c'est le rendement YTD (year-to-date).
    Retourne DataFrame avec colonnes year, return_pct.
    """
    today = date.today()
    rows = []
    for year in years:
        start = date(year, 1, 1)
        end = date(year, 12, 31) if year < today.year else today
        hist = _fetch_native(ticker, start, end)
        if hist.empty or len(hist) < 2:
            rows.append({"year": year, "return_pct": None})
            continue
        first = float(hist["Close"].iloc[0])
        last = float(hist["Close"].iloc[-1])
        rows.append({"year": year, "return_pct": (last - first) / first * 100})
    return pd.DataFrame(rows)


def ticker_exists(ticker: str) -> bool:
    """Vérifie qu'un ticker Yahoo Finance retourne au moins un cours récent.

    Utilisé avant de sauvegarder un mapping utilisateur, pour éviter les
    fautes de frappe ou tickers inexistants.
    """
    if not ticker or not ticker.strip():
        return False
    today = date.today()
    hist = _fetch_native(ticker.strip().upper(), today - timedelta(days=14), today)
    return not hist.empty


def fetch_current_price_eur(ticker: str) -> float | None:
    """Dernier cours connu en EUR, ou None si indisponible."""
    today = date.today()
    hist = _fetch_native(ticker, today - timedelta(days=10), today)
    if hist.empty:
        return None
    native = float(hist["Close"].iloc[-1])
    if pd.isna(native) or native <= 0:
        return None

    currency = ticker_currency(ticker)
    if currency == "EUR":
        return native

    fx_hist = _fetch_native(f"EUR{currency}=X", today - timedelta(days=10), today)
    if fx_hist.empty:
        return None
    fx = float(fx_hist["Close"].iloc[-1])
    if pd.isna(fx) or fx <= 0:
        return None
    return native / fx
