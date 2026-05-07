"""Calculs de KPI: P&L réalisé en FIFO et agrégations par produit."""

import pandas as pd

EPSILON = 1e-9  # tolérance pour comparer des floats

REALIZED_COLUMNS = [
    "sell_datetime", "first_buy_datetime", "product", "isin", "quantity",
    "avg_buy_price", "sell_price", "cost_basis_eur", "proceeds_eur",
    "pnl_eur", "fx_pnl_eur", "pnl_pct", "holding_days",
]

OPEN_POSITION_COLUMNS = [
    "isin", "product", "quantity_remaining", "avg_cost_per_share_eur",
    "cost_basis_eur", "oldest_buy_date",
]


def _empty_realized(warnings: list[str] | None = None) -> pd.DataFrame:
    df = pd.DataFrame(columns=REALIZED_COLUMNS)
    df.attrs["warnings"] = warnings or []
    return df


def _empty_open_positions(warnings: list[str] | None = None) -> pd.DataFrame:
    df = pd.DataFrame(columns=OPEN_POSITION_COLUMNS)
    df.attrs["warnings"] = warnings or []
    return df


def _safe_divide(numerator: float, denominator: float) -> float:
    if pd.isna(numerator) or pd.isna(denominator):
        return 0.0
    return numerator / denominator if abs(denominator) > EPSILON else 0.0


def _clean_fx_rate(value: float) -> float:
    return 1.0 if pd.isna(value) or abs(value) <= EPSILON else float(value)


def compute_realized_pnl(df: pd.DataFrame) -> pd.DataFrame:
    """Calcule le P&L réalisé en méthode FIFO.

    Pour chaque vente, on identifie quels achats antérieurs sont consommés
    (les plus anciens d'abord), et on en déduit la plus/moins-value.
    Les frais sont déjà inclus via `net_eur` (cash réel).

    Retourne une ligne par vente clôturée.
    """
    records = []
    warnings = []

    if df.empty:
        return _empty_realized()

    # On groupe par ISIN pour avoir une file FIFO indépendante par titre
    for isin, group in df.sort_values("datetime").groupby("isin"):
        buy_queue: list[dict] = []

        for _, row in group.iterrows():
            qty = row["quantity"]
            net_eur = row["net_eur"]
            amount_local = row["amount_local"]
            fx_at_trade = _clean_fx_rate(row["fx_rate"])  # USD/EUR au moment du trade (1.0 si EUR-EUR)

            if pd.isna(qty) or abs(qty) <= EPSILON:
                continue

            if qty > 0:
                buy_queue.append({
                    "qty_remaining": qty,
                    "cost_per_share_eur": _safe_divide(abs(net_eur), qty),
                    "price_local_per_share": _safe_divide(abs(amount_local), qty),
                    "fx_at_buy": fx_at_trade,
                    "datetime": row["datetime"],
                })
                continue

            # Vente: on consomme la file FIFO
            qty_to_sell = abs(qty)
            proceeds_per_share = _safe_divide(net_eur, qty_to_sell)
            sell_price_local = _safe_divide(abs(amount_local), qty_to_sell)
            cost_basis = 0.0
            qty_matched = 0.0
            fx_pnl = 0.0
            first_buy_dt = None

            while qty_to_sell > EPSILON and buy_queue:
                lot = buy_queue[0]
                if first_buy_dt is None:
                    first_buy_dt = lot["datetime"]
                matched = min(qty_to_sell, lot["qty_remaining"])
                cost_basis += matched * lot["cost_per_share_eur"]
                qty_matched += matched

                # P&L purement lié à la conversion FX (vaut 0 si EUR-EUR)
                fx_pnl += (
                    matched
                    * sell_price_local
                    * (_safe_divide(1.0, fx_at_trade) - _safe_divide(1.0, lot["fx_at_buy"]))
                )

                lot["qty_remaining"] -= matched
                qty_to_sell -= matched
                if lot["qty_remaining"] <= EPSILON:
                    buy_queue.pop(0)

            if qty_matched == 0:
                warnings.append(
                    f"Vente ignorée sans achat antérieur dans l'historique: {row['product']} "
                    f"({isin}) le {row['datetime']:%d/%m/%Y}."
                )
                continue

            if qty_to_sell > EPSILON:
                warnings.append(
                    f"Vente partiellement matchée: {row['product']} ({isin}) le "
                    f"{row['datetime']:%d/%m/%Y}. Quantité vendue non retrouvée dans "
                    f"l'historique: {qty_to_sell:.4f}."
                )

            proceeds = qty_matched * proceeds_per_share
            pnl = proceeds - cost_basis
            records.append({
                "sell_datetime": row["datetime"],
                "first_buy_datetime": first_buy_dt,
                "product": row["product"],
                "isin": isin,
                "quantity": qty_matched,
                "avg_buy_price": _safe_divide(cost_basis, qty_matched),
                "sell_price": proceeds_per_share,
                "cost_basis_eur": cost_basis,
                "proceeds_eur": proceeds,
                "pnl_eur": pnl,
                "fx_pnl_eur": fx_pnl,
                "pnl_pct": _safe_divide(pnl, cost_basis) * 100,
                "holding_days": (row["datetime"] - first_buy_dt).days,
            })

    if not records:
        return _empty_realized(warnings)

    result = pd.DataFrame(records, columns=REALIZED_COLUMNS)
    result.attrs["warnings"] = warnings
    return result


def compute_open_positions(df: pd.DataFrame) -> pd.DataFrame:
    """Calcule les positions ouvertes après FIFO.

    Pour chaque ISIN, on rejoue les achats/ventes en méthode FIFO et on
    retourne les lots restants agrégés (qté totale, prix de revient moyen
    pondéré, date du plus ancien achat encore en portefeuille).
    """
    rows = []
    warnings = []

    if df.empty:
        return _empty_open_positions()

    for isin, group in df.sort_values("datetime").groupby("isin"):
        buy_queue: list[dict] = []

        for _, row in group.iterrows():
            qty = row["quantity"]
            net_eur = row["net_eur"]

            if pd.isna(qty) or abs(qty) <= EPSILON:
                continue

            if qty > 0:
                buy_queue.append({
                    "qty_remaining": qty,
                    "cost_per_share_eur": _safe_divide(abs(net_eur), qty),
                    "datetime": row["datetime"],
                })
                continue

            qty_to_sell = abs(qty)
            while qty_to_sell > EPSILON and buy_queue:
                lot = buy_queue[0]
                matched = min(qty_to_sell, lot["qty_remaining"])
                lot["qty_remaining"] -= matched
                qty_to_sell -= matched
                if lot["qty_remaining"] <= EPSILON:
                    buy_queue.pop(0)

            if qty_to_sell > EPSILON:
                warnings.append(
                    f"Vente supérieure aux achats connus: {row['product']} ({isin}) le "
                    f"{row['datetime']:%d/%m/%Y}. Quantité non matchée: {qty_to_sell:.4f}."
                )

        if not buy_queue:
            continue

        total_qty = sum(lot["qty_remaining"] for lot in buy_queue)
        total_cost = sum(
            lot["qty_remaining"] * lot["cost_per_share_eur"] for lot in buy_queue
        )
        rows.append({
            "isin": isin,
            "product": group["product"].iloc[0],
            "quantity_remaining": total_qty,
            "avg_cost_per_share_eur": _safe_divide(total_cost, total_qty),
            "cost_basis_eur": total_cost,
            "oldest_buy_date": min(lot["datetime"] for lot in buy_queue),
        })

    if not rows:
        return _empty_open_positions(warnings)

    result = pd.DataFrame(rows, columns=OPEN_POSITION_COLUMNS)
    result.attrs["warnings"] = warnings
    return result


def summarize_by_product(realized: pd.DataFrame) -> pd.DataFrame:
    """Agrège le P&L réalisé par produit (top/flop)."""
    if realized.empty:
        return pd.DataFrame(
            columns=[
                "product", "isin", "trades_count", "total_pnl_eur",
                "total_cost_basis_eur", "total_proceeds_eur",
                "avg_holding_days", "pnl_pct",
            ]
        )

    summary = (
        realized.groupby(["product", "isin"], as_index=False)
        .agg(
            trades_count=("pnl_eur", "size"),
            total_pnl_eur=("pnl_eur", "sum"),
            total_cost_basis_eur=("cost_basis_eur", "sum"),
            total_proceeds_eur=("proceeds_eur", "sum"),
            avg_holding_days=("holding_days", "mean"),
        )
    )
    summary["pnl_pct"] = (
        summary["total_pnl_eur"] / summary["total_cost_basis_eur"].replace(0, pd.NA)
    ).fillna(0) * 100
    return summary.sort_values("total_pnl_eur", ascending=False).reset_index(drop=True)
