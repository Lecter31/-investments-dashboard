"""Mapping ISIN -> ticker Yahoo Finance.

Yahoo Finance n'utilise pas les ISIN. Les tickers ont un suffixe selon la place
de cotation primaire:
  - Pas de suffixe = US (NYSE / Nasdaq)
  - .PA = Euronext Paris
  - .DE = Xetra (Allemagne)
  - .L  = London Stock Exchange
  - .AS = Amsterdam
  - .T  = Tokyo
  - .MI = Milan, etc.

Deux niveaux de mapping:
  - ISIN_TO_TICKER (en dur dans ce fichier) = "seed" connu pour le portefeuille initial
  - tickers_user.json (à côté de ce fichier) = ajouts/overrides via l'UI

La fusion (get_ticker_mapping) donne la priorité au JSON utilisateur,
pour qu'on puisse override un mapping hardcodé si besoin.
"""

from __future__ import annotations
import json
from pathlib import Path

USER_MAPPINGS_FILE = Path(__file__).parent / "tickers_user.json"

ISIN_TO_TICKER: dict[str, str] = {
    # Actions US (cotées NYSE / Nasdaq)
    "US0231351067": "AMZN",   # Amazon
    "US02079K3059": "GOOGL",  # Alphabet Class A
    "US0378331005": "AAPL",   # Apple
    "US0970231058": "BA",     # Boeing
    "US22788C1053": "CRWD",   # CrowdStrike
    "US2546871060": "DIS",    # Walt Disney
    "US4581401001": "INTC",   # Intel
    "US5949181045": "MSFT",   # Microsoft
    "US6541061031": "NKE",    # Nike Class B
    "US67066G1040": "NVDA",   # Nvidia
    "US68389X1054": "ORCL",   # Oracle
    "US76954A1034": "RIVN",   # Rivian
    "US8740391003": "TSM",    # TSMC ADR
    "US8740541094": "TTWO",   # Take-Two
    "US88160R1014": "TSLA",   # Tesla

    # ADR / cross-listing — ticker choisi pour matcher la devise dominante de tes trades
    "JP3435000009": "SONY",      # Sony Group (ADR US, USD)
    "NL00150001Q9": "STLAP.PA",  # Stellantis sur Paris en EUR (tu trades surtout sur EPA)
    "NL0010273215": "ASML.AS",   # ASML sur Amsterdam en EUR (tu trades sur EAM)

    # Actions Euronext Paris
    "FR0000054470": "UBI.PA",   # Ubisoft
    "FR0000120271": "TTE.PA",   # TotalEnergies
    "FR0000121014": "MC.PA",    # LVMH
    "FR0000131906": "RNO.PA",   # Renault
    "FR0010112524": "NXI.PA",   # Nexity
    "FR0010220475": "ALO.PA",   # Alstom
    "FR0010908533": "EDEN.PA",  # Edenred

    # ETF (Euronext / LSE / Xetra)
    "IE000OJ5TQP4": "NATO.L",   # Future of Defence UCITS - ACC
    "IE000U9ODG19": "DFNG.L",   # iShares Global Aerospace & Defence
    "IE000YYE6WK5": "DFEN.DE",  # VanEck Defense
    # IE000I7E6HL0 (Future of European Defence Screened): pas (encore?) sur Yahoo Finance
}


def load_user_mappings() -> dict[str, str]:
    """Charge le mapping utilisateur depuis le JSON. Retourne {} si absent ou corrompu."""
    if not USER_MAPPINGS_FILE.exists():
        return {}
    try:
        data = json.loads(USER_MAPPINGS_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        # On ne garde que les paires str->str pour éviter les surprises
        return {str(k): str(v) for k, v in data.items() if v}
    except (json.JSONDecodeError, OSError):
        return {}


def save_user_mapping(isin: str, ticker: str) -> None:
    """Ajoute ou met à jour un mapping utilisateur dans le JSON."""
    mappings = load_user_mappings()
    mappings[isin.strip()] = ticker.strip().upper()
    _write_user_mappings(mappings)


def remove_user_mapping(isin: str) -> bool:
    """Supprime un mapping utilisateur. Retourne True si le mapping existait."""
    mappings = load_user_mappings()
    if isin in mappings:
        del mappings[isin]
        _write_user_mappings(mappings)
        return True
    return False


def _write_user_mappings(mappings: dict[str, str]) -> None:
    USER_MAPPINGS_FILE.write_text(
        json.dumps(mappings, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )


def get_ticker_mapping() -> dict[str, str]:
    """Mapping fusionné: les overrides utilisateur ont la priorité sur le hardcoded."""
    return {**ISIN_TO_TICKER, **load_user_mappings()}


def get_ticker(isin: str) -> str | None:
    """Retourne le ticker Yahoo Finance pour un ISIN, None si non mappé."""
    return get_ticker_mapping().get(isin)
