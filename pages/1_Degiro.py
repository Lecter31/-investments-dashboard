from datetime import date
from pathlib import Path
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from data_loader import load_portfolio, load_transactions
from kpi import compute_open_positions, compute_realized_pnl, summarize_by_product
from prices import (
    fetch_current_price_eur,
    fetch_history_eur,
    fetch_yearly_index_returns,
    ticker_exists,
)
from tickers import (
    get_ticker_mapping,
    load_user_mappings,
    remove_user_mapping,
    save_user_mapping,
)

DEFAULT_CSV = Path.home() / "Documents/Finance/Degiro/Exports/Transactions.csv"
DEFAULT_PORTFOLIO = Path.home() / "Documents/Finance/Degiro/Exports/Portfolio.csv"
PORTFOLIO_CANDIDATES = [
    DEFAULT_PORTFOLIO,
    Path.home() / "Downloads/Portfolio.csv",
]

st.set_page_config(page_title="Degiro Dashboard", page_icon="📊", layout="wide")
st.title("Degiro Dashboard")


def fmt_eur(value: float, with_sign: bool = False) -> str:
    """Formate un montant EUR avec espace fine séparateur de milliers."""
    if pd.isna(value):
        return "n/a"
    fmt = f"{value:+,.0f} €" if with_sign else f"{value:,.0f} €"
    return fmt.replace(",", " ")


def find_existing_file(paths: list[Path]) -> Path | None:
    """Retourne le premier fichier existant dans une liste de chemins candidats."""
    for path in paths:
        if path.exists() and path.is_file():
            return path
    return None


# === Chargement des données ===
uploaded = st.file_uploader("Dépose ton export Degiro (CSV)", type="csv")
try:
    if uploaded is not None:
        df = load_transactions(uploaded)
        source = f"fichier uploadé ({uploaded.name})"
    elif DEFAULT_CSV.exists():
        df = load_transactions(DEFAULT_CSV)
        source = f"fichier par défaut ({DEFAULT_CSV})"
    else:
        st.info("Dépose un export CSV pour commencer.")
        st.stop()
except ValueError as e:
    st.error(f"❌ Impossible de lire le CSV : {e}")
    st.stop()

st.caption(f"Source: {source}")
if df.attrs.get("dropped_rows", 0):
    st.caption(
        f"{df.attrs['dropped_rows']} ligne(s) non transactionnelles ignorée(s) "
        "(ex: ligne fantôme Degiro)."
    )

# Mapping ISIN -> ticker (hardcoded + ajouts utilisateur via UI)
ticker_mapping = get_ticker_mapping()

# Calculs sur le dataset complet (FIFO a besoin de tout l'historique)
realized_full = compute_realized_pnl(df)
if realized_full.attrs.get("warnings"):
    with st.expander("Points d'attention sur le calcul FIFO"):
        for warning in realized_full.attrs["warnings"]:
            st.warning(warning)

# === Filtre période ===
years_with_data = sorted(
    {int(y) for y in df["datetime"].dt.year.dropna().unique()},
    reverse=True,
)
period = st.selectbox(
    "Période",
    options=["Tout"] + [str(y) for y in years_with_data],
    index=0,
    help="Filtre les KPI et le top/flop. La section 'Performance par année' montre toujours toutes les années.",
)

if period == "Tout":
    df_period = df
    realized_period = realized_full
    period_label = "depuis le début"
else:
    year = int(period)
    df_period = df[df["datetime"].dt.year == year]
    if realized_full.empty:
        realized_period = realized_full
    else:
        realized_period = realized_full[realized_full["sell_datetime"].dt.year == year]
    period_label = f"en {year}"

summary = summarize_by_product(realized_period)

# === Vue d'ensemble ===
st.subheader(f"Vue d'ensemble — {period_label}")

total_buys_cash = df_period.loc[df_period["quantity"] > 0, "net_eur"].abs().sum()
total_fees = df_period["fees_total"].sum()
total_pnl = realized_period["pnl_eur"].sum() if not realized_period.empty else 0.0
total_fx_pnl = realized_period["fx_pnl_eur"].sum() if not realized_period.empty else 0.0
total_cost_basis_closed = (
    realized_period["cost_basis_eur"].sum() if not realized_period.empty else 0.0
)
return_pct = (total_pnl / total_cost_basis_closed * 100) if total_cost_basis_closed else 0.0
winning_pct = (realized_period["pnl_eur"] > 0).mean() * 100 if not realized_period.empty else 0.0
nb_fx_trades = (realized_period["fx_pnl_eur"].abs() > 0.01).sum() if not realized_period.empty else 0

row1 = st.columns(4)
row1[0].metric("Transactions", len(df_period))
row1[1].metric(
    "Volume d'achats",
    fmt_eur(total_buys_cash),
    help="Somme brute de tous les ordres d'achat. Si tu rachètes un titre vendu plus tôt, il est recompté.",
)
row1[2].metric("Frais totaux payés", fmt_eur(total_fees))
row1[3].metric(
    "P&L FX",
    fmt_eur(total_fx_pnl, with_sign=True),
    help=(
        f"Gain/perte uniquement dû à la conversion EUR↔USD entre achat et vente. "
        f"Calculé sur {nb_fx_trades} ventes en USD (les ventes EUR-EUR n'ont pas d'impact FX)."
    ),
)

row2 = st.columns(3)
row2[0].metric(
    "P&L réalisé",
    fmt_eur(total_pnl, with_sign=True),
    help=f"Plus/moins-value sur les ventes clôturées (FIFO, frais et FX inclus). Dont FX: {fmt_eur(total_fx_pnl, with_sign=True)}.",
)
row2[1].metric(
    "Rendement",
    f"{return_pct:+.1f}%",
    help=f"P&L réalisé divisé par le capital engagé sur les positions clôturées ({fmt_eur(total_cost_basis_closed)}).",
)
row2[2].metric(
    "% trades gagnants",
    f"{winning_pct:.0f}%",
    help=f"Sur {len(realized_period)} ventes clôturées dans cette période.",
)

# === Portefeuille actuel (snapshot, indépendant du filtre période) ===
st.divider()
st.subheader("Portefeuille actuel")

uploaded_pf = st.file_uploader(
    "Optionnel : upload de Portfolio.csv pour les valeurs officielles Degiro + le cash",
    type="csv",
    key="portfolio_uploader",
)

# Détermination de la source des cours actuels
pf_positions = pd.DataFrame()
portfolio_cash = 0.0
portfolio_source = ""

try:
    if uploaded_pf is not None:
        pf_positions, portfolio_cash = load_portfolio(uploaded_pf)
        portfolio_source = f"Portfolio.csv ({uploaded_pf.name})"
    else:
        default_portfolio = find_existing_file(PORTFOLIO_CANDIDATES)
        if default_portfolio is not None:
            pf_positions, portfolio_cash = load_portfolio(default_portfolio)
            portfolio_source = f"Portfolio.csv local ({default_portfolio})"
except ValueError as e:
    st.error(f"Erreur Portfolio.csv: {e}")
    pf_positions = pd.DataFrame()

# Fallback yfinance si pas de Portfolio.csv
open_pos = compute_open_positions(df)
if open_pos.attrs.get("warnings"):
    with st.expander("Points d'attention sur les positions ouvertes"):
        for warning in open_pos.attrs["warnings"]:
            st.warning(warning)

if open_pos.empty:
    st.info("Aucune position ouverte trouvée dans tes transactions.")
else:
    if not pf_positions.empty:
        st.caption(f"Source des cours : {portfolio_source} — cash inclus.")
        merged = open_pos.merge(
            pf_positions[["isin", "quantity", "value_eur"]].rename(
                columns={"quantity": "quantity_actual", "value_eur": "current_value_eur"}
            ),
            on="isin",
            how="left",
        )
        missing_from_portfolio = merged[merged["current_value_eur"].isna()]
        if not missing_from_portfolio.empty:
            st.warning(
                "Certaines positions calculées depuis les transactions sont absentes du Portfolio.csv : "
                + ", ".join(missing_from_portfolio["product"].head(5).tolist())
            )

        qty_diff = (
            merged["quantity_actual"].fillna(merged["quantity_remaining"])
            - merged["quantity_remaining"]
        ).abs()
        mismatched_qty = merged[qty_diff > 1e-6]
        if not mismatched_qty.empty:
            st.warning(
                "Écart de quantité entre Transactions.csv et Portfolio.csv pour : "
                + ", ".join(mismatched_qty["product"].head(5).tolist())
            )

        merged["close_eur"] = pd.NA
        valid_qty = merged["quantity_actual"].notna() & (merged["quantity_actual"].abs() > 1e-9)
        merged.loc[valid_qty, "close_eur"] = (
            merged.loc[valid_qty, "current_value_eur"]
            / merged.loc[valid_qty, "quantity_actual"]
        )
    else:
        st.caption(
            "Source des cours : yfinance (cash inconnu — uploade Portfolio.csv pour le voir). "
            "Pour les ETF, privilégie Portfolio.csv car Yahoo peut retourner une classe de cotation différente."
        )
        with st.spinner("Récupération des cours actuels…"):
            rows = []
            for _, row in open_pos.iterrows():
                ticker = ticker_mapping.get(row["isin"])
                if not ticker:
                    continue
                px_eur = fetch_current_price_eur(ticker)
                if px_eur is None:
                    continue
                rows.append({
                    "isin": row["isin"],
                    "close_eur": px_eur,
                    "current_value_eur": px_eur * row["quantity_remaining"],
                    "quantity_actual": row["quantity_remaining"],
                })
        enriched = pd.DataFrame(
            rows,
            columns=["isin", "close_eur", "current_value_eur", "quantity_actual"],
        )
        merged = open_pos.merge(enriched, on="isin", how="left")
        missing_prices = merged[merged["current_value_eur"].isna()]
        if not missing_prices.empty:
            st.warning(
                "Cours yfinance indisponible pour : "
                + ", ".join(missing_prices["product"].head(5).tolist())
                + ". Uploade Portfolio.csv pour utiliser les valeurs officielles Degiro."
            )

    # P&L latent
    merged["unrealized_pnl_eur"] = merged["current_value_eur"] - merged["cost_basis_eur"]
    merged["unrealized_pnl_pct"] = (
        merged["unrealized_pnl_eur"] / merged["cost_basis_eur"] * 100
    )

    # P&L réalisé passé sur le même titre (pour le "P&L cumulé")
    if realized_full.empty:
        merged["past_realized_pnl"] = 0.0
    else:
        realized_per_isin = (
            realized_full.groupby("isin", as_index=False)["pnl_eur"]
            .sum()
            .rename(columns={"pnl_eur": "past_realized_pnl"})
        )
        merged = merged.merge(realized_per_isin, on="isin", how="left")
        merged["past_realized_pnl"] = merged["past_realized_pnl"].fillna(0.0)

    merged["total_pnl_eur"] = merged["unrealized_pnl_eur"] + merged["past_realized_pnl"]

    # === KPI cards portefeuille ===
    priced_mask = merged["current_value_eur"].notna()
    total_cost_basis = merged["cost_basis_eur"].sum()
    priced_cost_basis = merged.loc[priced_mask, "cost_basis_eur"].sum()
    total_current_value = merged["current_value_eur"].sum(skipna=True)
    total_unrealized = merged["unrealized_pnl_eur"].sum(skipna=True)
    unrealized_pct = total_unrealized / priced_cost_basis * 100 if priced_cost_basis else 0
    portfolio_total = total_current_value + portfolio_cash

    pc1, pc2, pc3, pc4, pc5 = st.columns(5)
    pc1.metric(
        "Capital engagé",
        fmt_eur(total_cost_basis),
        help="Coût FIFO des positions encore détenues (somme des prix d'achat moyens × quantités).",
    )
    pc2.metric("Valorisation positions", fmt_eur(total_current_value))
    pc3.metric(
        "P&L latent",
        fmt_eur(total_unrealized, with_sign=True),
        delta=f"{unrealized_pct:+.1f}%",
        help="Valorisation actuelle − capital engagé. Tant que tu n'as pas vendu, ce P&L n'est pas encaissé.",
    )
    pc4.metric("Cash", fmt_eur(portfolio_cash))
    pc5.metric(
        "Valeur totale",
        fmt_eur(portfolio_total),
        help="Positions + cash. Ton patrimoine Degiro au total.",
    )

    # === Pie chart d'allocation ===
    pie_df = merged[
        [
            "product",
            "current_value_eur",
            "unrealized_pnl_eur",
            "unrealized_pnl_pct",
            "total_pnl_eur",
        ]
    ].dropna(subset=["current_value_eur"]).copy()
    if portfolio_cash > 0:
        pie_df = pd.concat(
            [
                pie_df,
                pd.DataFrame([
                    {
                        "product": "💰 Cash",
                        "current_value_eur": portfolio_cash,
                        "unrealized_pnl_eur": pd.NA,
                        "unrealized_pnl_pct": pd.NA,
                        "total_pnl_eur": pd.NA,
                    }
                ]),
            ],
            ignore_index=True,
        )
    if not pie_df.empty:
        pie_df = pie_df.sort_values("current_value_eur", ascending=False).copy()
        pie_total = pie_df["current_value_eur"].sum()
        pie_df["hover_value"] = pie_df["current_value_eur"].apply(fmt_eur)
        pie_df["hover_allocation"] = (
            pie_df["current_value_eur"] / pie_total * 100
        ).apply(lambda v: f"{v:.2f}%" if pd.notna(v) else "n/a")
        pie_df["hover_latent_pnl"] = pie_df["unrealized_pnl_eur"].apply(
            lambda v: fmt_eur(v, with_sign=True) if pd.notna(v) else "n/a"
        )
        pie_df["hover_latent_pct"] = pie_df["unrealized_pnl_pct"].apply(
            lambda v: f"{v:+.2f}%" if pd.notna(v) else "n/a"
        )
        pie_df["hover_total_pnl"] = pie_df["total_pnl_eur"].apply(
            lambda v: fmt_eur(v, with_sign=True) if pd.notna(v) else "n/a"
        )
        pie_df["hover_text"] = pie_df.apply(
            lambda row: (
                f"<b>{row['product']}</b><br>"
                f"Valeur actuelle: {row['hover_value']}<br>"
                f"Allocation: {row['hover_allocation']}<br>"
                f"P&L latent: {row['hover_latent_pnl']} ({row['hover_latent_pct']})<br>"
                f"P&L cumulé: {row['hover_total_pnl']}"
            ),
            axis=1,
        )

        fig_pie = px.pie(
            pie_df,
            values="current_value_eur",
            names="product",
            hole=0.4,
        )
        fig_pie.update_traces(
            hovertext=pie_df["hover_text"],
            texttemplate="%{label}<br>%{percent:.1%}",
            textposition="outside",
            hovertemplate="%{hovertext}<extra></extra>",
        )
        fig_pie.update_layout(
            height=420,
            margin=dict(l=0, r=0, t=20, b=0),
            showlegend=False,
        )
        st.plotly_chart(fig_pie, use_container_width=True)

    # === Tableau détaillé ===
    table_df = merged.assign(
        days_since_first_buy=(
            (pd.Timestamp.now() - merged["oldest_buy_date"]).dt.days
        ),
    )[
        [
            "product", "quantity_remaining", "avg_cost_per_share_eur",
            "close_eur", "current_value_eur",
            "unrealized_pnl_eur", "unrealized_pnl_pct",
            "past_realized_pnl", "total_pnl_eur",
            "days_since_first_buy",
        ]
    ].rename(
        columns={
            "product": "Produit",
            "quantity_remaining": "Qté",
            "avg_cost_per_share_eur": "Prix achat moy. (€)",
            "close_eur": "Cours actuel (€)",
            "current_value_eur": "Valeur (€)",
            "unrealized_pnl_eur": "P&L latent (€)",
            "unrealized_pnl_pct": "P&L latent (%)",
            "past_realized_pnl": "P&L réalisé passé (€)",
            "total_pnl_eur": "P&L cumulé (€)",
            "days_since_first_buy": "Détenue depuis (j)",
        }
    ).sort_values("Valeur (€)", ascending=False)

    st.dataframe(
        table_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Qté": st.column_config.NumberColumn(format="%.0f"),
            "Prix achat moy. (€)": st.column_config.NumberColumn(format="%.2f"),
            "Cours actuel (€)": st.column_config.NumberColumn(format="%.2f"),
            "Valeur (€)": st.column_config.NumberColumn(format="%.0f"),
            "P&L latent (€)": st.column_config.NumberColumn(format="%+.0f"),
            "P&L latent (%)": st.column_config.NumberColumn(format="%+.1f%%"),
            "P&L réalisé passé (€)": st.column_config.NumberColumn(format="%+.0f"),
            "P&L cumulé (€)": st.column_config.NumberColumn(format="%+.0f"),
            "Détenue depuis (j)": st.column_config.NumberColumn(format="%.0f"),
        },
    )

    st.caption(
        "**P&L cumulé** = P&L latent (sur ce que tu détiens encore) + P&L réalisé passé sur le même "
        "titre (trades clôturés). C'est le résultat total de tes interventions sur cette action depuis 2022."
    )

st.divider()

# === Top / Flop ===
st.subheader(f"Top / Flop par action — {period_label}")
if summary.empty:
    st.info("Aucune position clôturée pour cette période.")
else:
    # Pré-formatage des valeurs en strings Python, puis injection brute dans l'hovertemplate
    # (plus robuste que les format strings d3 de Plotly qui ignorent parfois "+,.0f")
    chart_df = (
        summary.assign(
            pnl_label=summary["total_pnl_eur"].apply(lambda v: fmt_eur(v, with_sign=True)),
            hover_pnl=summary["total_pnl_eur"].apply(lambda v: fmt_eur(v, with_sign=True)),
            hover_rendement=summary["pnl_pct"].apply(lambda v: f"{v:+.2f} %"),
            hover_investi=summary["total_cost_basis_eur"].apply(lambda v: fmt_eur(v)),
            hover_jours=summary["avg_holding_days"].apply(lambda v: f"{v:.0f}"),
        )
        .rename(
            columns={
                "product": "Produit",
                "total_pnl_eur": "P&L (€)",
                "pnl_pct": "Rendement (%)",
                "trades_count": "Nb ventes",
                "avg_holding_days": "Jours détenus moy.",
                "total_cost_basis_eur": "Investi (€)",
            }
        )
        .sort_values("P&L (€)")
    )

    fig = px.bar(
        chart_df,
        x="P&L (€)",
        y="Produit",
        orientation="h",
        color="P&L (€)",
        color_continuous_scale=["#c0392b", "#ecf0f1", "#27ae60"],
        color_continuous_midpoint=0,
        text="pnl_label",
        custom_data=["hover_pnl", "hover_rendement", "hover_investi", "Nb ventes", "hover_jours"],
    )
    fig.update_traces(
        textposition="outside",
        textfont=dict(size=14, weight="bold"),
        cliponaxis=False,
        hovertemplate=(
            "<b>%{y}</b><br>"
            "P&L: %{customdata[0]}<br>"
            "Rendement: %{customdata[1]}<br>"
            "Investi: %{customdata[2]}<br>"
            "Nb ventes: %{customdata[3]}<br>"
            "Jours détenus moy.: %{customdata[4]}"
            "<extra></extra>"
        ),
    )
    fig.update_layout(
        height=max(350, 32 * len(chart_df)),
        coloraxis_showscale=False,
        margin=dict(l=0, r=120, t=10, b=10),
        yaxis=dict(tickfont=dict(size=12)),
        xaxis=dict(title="P&L réalisé (€)"),
        hoverlabel=dict(font_size=13),
    )
    st.plotly_chart(fig, use_container_width=True)

    table_df = chart_df.sort_values("P&L (€)", ascending=False)[
        ["Produit", "Nb ventes", "Investi (€)", "P&L (€)", "Rendement (%)", "Jours détenus moy."]
    ]
    st.dataframe(
        table_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Investi (€)": st.column_config.NumberColumn(format="%.0f"),
            "P&L (€)": st.column_config.NumberColumn(format="%+.0f"),
            "Rendement (%)": st.column_config.NumberColumn(format="%+.1f%%"),
            "Jours détenus moy.": st.column_config.NumberColumn(format="%.0f"),
        },
    )

# === Performance par année (toujours toutes les années) ===
st.subheader("Performance par année (toutes années)")
if realized_full.empty:
    st.info("Aucune vente clôturée à analyser.")
else:
    yearly = (
        realized_full.assign(year=realized_full["sell_datetime"].dt.year)
        .groupby("year", as_index=False)
        .agg(
            pnl_eur=("pnl_eur", "sum"),
            cost_basis=("cost_basis_eur", "sum"),
            trades=("pnl_eur", "size"),
        )
        .sort_values("year")
    )
    yearly["return_pct"] = yearly["pnl_eur"] / yearly["cost_basis"] * 100
    yearly["pnl_label"] = yearly["pnl_eur"].apply(lambda v: fmt_eur(v, with_sign=True))
    yearly["return_label"] = yearly["return_pct"].apply(lambda v: f"{v:+.2f} %")
    yearly["cost_basis_label"] = yearly["cost_basis"].apply(fmt_eur)
    yearly["year_str"] = yearly["year"].astype(str)

    col_y1, col_y2 = st.columns(2)

    yearly_hover = (
        "<b>Année %{x}</b><br>"
        "P&L: %{customdata[0]}<br>"
        "Rendement: %{customdata[1]}<br>"
        "Capital engagé: %{customdata[2]}<br>"
        "Ventes clôturées: %{customdata[3]}"
        "<extra></extra>"
    )

    with col_y1:
        fig_y_eur = px.bar(
            yearly,
            x="year_str",
            y="pnl_eur",
            color="pnl_eur",
            color_continuous_scale=["#c0392b", "#ecf0f1", "#27ae60"],
            color_continuous_midpoint=0,
            text="pnl_label",
            labels={"pnl_eur": "P&L (€)", "year_str": "Année"},
            custom_data=["pnl_label", "return_label", "cost_basis_label", "trades"],
        )
        fig_y_eur.update_traces(
            textposition="outside",
            textfont=dict(size=13, weight="bold"),
            hovertemplate=yearly_hover,
        )
        fig_y_eur.update_layout(
            title="P&L réalisé en €",
            coloraxis_showscale=False,
            height=350,
            margin=dict(l=0, r=0, t=40, b=0),
            xaxis=dict(type="category"),
        )
        st.plotly_chart(fig_y_eur, use_container_width=True)

    with col_y2:
        fig_y_pct = px.bar(
            yearly,
            x="year_str",
            y="return_pct",
            color="return_pct",
            color_continuous_scale=["#c0392b", "#ecf0f1", "#27ae60"],
            color_continuous_midpoint=0,
            text="return_label",
            labels={"return_pct": "Rendement (%)", "year_str": "Année"},
            custom_data=["pnl_label", "return_label", "cost_basis_label", "trades"],
        )
        fig_y_pct.update_traces(
            textposition="outside",
            textfont=dict(size=13, weight="bold"),
            hovertemplate=yearly_hover,
        )
        fig_y_pct.update_layout(
            title="Rendement en %",
            coloraxis_showscale=False,
            height=350,
            margin=dict(l=0, r=0, t=40, b=0),
            xaxis=dict(type="category"),
        )
        st.plotly_chart(fig_y_pct, use_container_width=True)

    yearly_table = yearly.rename(
        columns={
            "year": "Année",
            "pnl_eur": "P&L (€)",
            "return_pct": "Rendement (%)",
            "cost_basis": "Capital engagé (€)",
            "trades": "Ventes clôturées",
        }
    )[["Année", "Ventes clôturées", "Capital engagé (€)", "P&L (€)", "Rendement (%)"]]
    st.dataframe(
        yearly_table,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Capital engagé (€)": st.column_config.NumberColumn(format="%.0f"),
            "P&L (€)": st.column_config.NumberColumn(format="%+.0f"),
            "Rendement (%)": st.column_config.NumberColumn(format="%+.1f%%"),
        },
    )

# === Comparaison aux marchés (S&P 500 et CAC 40) ===
st.subheader("Comparaison aux marchés (toutes années)")
st.caption(
    "Compare ton rendement annuel sur positions clôturées au rendement total des "
    "indices S&P 500 (US) et CAC 40 (France). Pour l'année en cours, c'est le rendement "
    "depuis le 1er janvier (YTD)."
)

if realized_full.empty:
    st.info("Pas encore de ventes clôturées à comparer.")
else:
    user_yearly_returns = (
        realized_full.assign(year=realized_full["sell_datetime"].dt.year)
        .groupby("year", as_index=False)
        .agg(pnl_eur=("pnl_eur", "sum"), cost_basis=("cost_basis_eur", "sum"))
    )
    user_yearly_returns["return_pct"] = (
        user_yearly_returns["pnl_eur"] / user_yearly_returns["cost_basis"] * 100
    )

    years_tuple = tuple(int(y) for y in sorted(user_yearly_returns["year"]))

    with st.spinner("Récupération des indices…"):
        sp500 = fetch_yearly_index_returns("^GSPC", years_tuple)
        cac40 = fetch_yearly_index_returns("^FCHI", years_tuple)

    # Concaténer pour le graphique groupé
    user_long = user_yearly_returns[["year", "return_pct"]].assign(serie="Toi")
    sp_long = sp500.assign(serie="S&P 500")
    cac_long = cac40.assign(serie="CAC 40")
    compare = pd.concat([user_long, sp_long, cac_long], ignore_index=True)
    compare["year_str"] = compare["year"].astype(str)
    compare["label"] = compare["return_pct"].apply(
        lambda v: f"{v:+.1f} %" if pd.notna(v) else "?"
    )

    color_map = {"Toi": "#2c3e50", "S&P 500": "#e67e22", "CAC 40": "#3498db"}

    fig = px.bar(
        compare,
        x="year_str",
        y="return_pct",
        color="serie",
        barmode="group",
        text="label",
        color_discrete_map=color_map,
        category_orders={"serie": ["Toi", "S&P 500", "CAC 40"]},
        labels={"year_str": "Année", "return_pct": "Rendement (%)", "serie": ""},
    )
    fig.update_traces(textposition="outside", textfont=dict(size=11, weight="bold"))
    fig.update_layout(
        height=420,
        margin=dict(l=0, r=0, t=10, b=0),
        xaxis=dict(type="category"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    st.plotly_chart(fig, use_container_width=True)

    # Tableau récap avec différentiel
    table = user_yearly_returns[["year", "return_pct"]].rename(columns={"return_pct": "Toi"})
    table = table.merge(sp500.rename(columns={"return_pct": "S&P 500"}), on="year", how="left")
    table = table.merge(cac40.rename(columns={"return_pct": "CAC 40"}), on="year", how="left")
    table["Toi vs S&P 500"] = table["Toi"] - table["S&P 500"]
    table["Toi vs CAC 40"] = table["Toi"] - table["CAC 40"]
    table = table.rename(columns={"year": "Année"})

    st.dataframe(
        table,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Toi": st.column_config.NumberColumn(format="%+.1f%%"),
            "S&P 500": st.column_config.NumberColumn(format="%+.1f%%"),
            "CAC 40": st.column_config.NumberColumn(format="%+.1f%%"),
            "Toi vs S&P 500": st.column_config.NumberColumn(format="%+.1f pts"),
            "Toi vs CAC 40": st.column_config.NumberColumn(format="%+.1f pts"),
        },
    )
    st.caption(
        "⚠️ Comparaison imparfaite : ton rendement est calculé sur les positions clôturées "
        "(FIFO), tandis que les indices reflètent un buy-and-hold sur l'année entière. "
        "Lecture en *points de pourcentage* : +5 pts = tu as battu l'indice de 5 points."
    )

# === Cours de vie d'une action ===
st.subheader("Cours de vie d'une action")
st.caption(
    "Cours convertis en EUR via les taux FX historiques. Tes opérations sont "
    "marquées au prix EUR effectif (incluant la conversion Degiro)."
)

unique_products = (
    df[["product", "isin"]]
    .drop_duplicates(subset=["isin"])
    .sort_values("product")
)
mappable = unique_products[unique_products["isin"].isin(ticker_mapping.keys())]
unmapped = unique_products[~unique_products["isin"].isin(ticker_mapping.keys())]

if mappable.empty:
    st.info("Aucun produit avec ticker mappé.")
else:
    label_to_isin = dict(zip(mappable["product"], mappable["isin"]))
    selected_product = st.selectbox("Produit", options=list(label_to_isin.keys()))
    selected_isin = label_to_isin[selected_product]
    ticker = ticker_mapping[selected_isin]

    product_trades = df[df["isin"] == selected_isin].copy()
    product_trades["effective_eur"] = (
        product_trades["amount_eur"].abs() / product_trades["quantity_abs"]
    )
    start_date = product_trades["datetime"].min().date()
    end_date = date.today()

    with st.spinner(f"Récupération des cours pour {ticker}…"):
        hist = fetch_history_eur(ticker, start_date, end_date)

    if hist.empty:
        st.warning(
            f"Aucune donnée Yahoo Finance trouvée pour `{ticker}`. "
            "Le ticker peut être incorrect, délisté, ou pas encore référencé chez Yahoo."
        )
        with st.expander("🔧 Corriger ce ticker (override)"):
            st.caption(
                f"Cherche le bon ticker pour **{selected_product}** sur "
                "https://finance.yahoo.com/ (suffixes courants : `.PA`, `.DE`, `.MI`, `.L`)."
            )
            with st.form(f"override_form_{selected_isin}", clear_on_submit=False):
                col_input, col_btn = st.columns([3, 1])
                new_ticker = col_input.text_input(
                    "Nouveau ticker",
                    placeholder=f"Ex: STLAP.PA pour Stellantis Paris",
                    label_visibility="collapsed",
                )
                override_submitted = col_btn.form_submit_button(
                    "Vérifier et override", type="primary"
                )

                if override_submitted:
                    if not new_ticker.strip():
                        st.error("Saisis un ticker avant de valider.")
                    else:
                        candidate = new_ticker.strip().upper()
                        with st.spinner(f"Vérification de {candidate}…"):
                            valid = ticker_exists(candidate)
                        if valid:
                            save_user_mapping(selected_isin, candidate)
                            st.success(
                                f"✅ {selected_product} → **{candidate}** "
                                "(override enregistré)."
                            )
                            st.rerun()
                        else:
                            st.error(
                                f"❌ Yahoo Finance ne reconnaît pas `{candidate}`. "
                                "Vérifie l'orthographe et le suffixe."
                            )
    else:
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=hist.index,
                y=hist["Close"],
                mode="lines",
                name="Cours (€)",
                line=dict(color="#3498db", width=1.5),
                hovertemplate="%{x|%d/%m/%Y}<br>%{y:.2f} €<extra></extra>",
            )
        )

        buys = product_trades[product_trades["quantity"] > 0]
        sells = product_trades[product_trades["quantity"] < 0]

        if not buys.empty:
            fig.add_trace(
                go.Scatter(
                    x=buys["datetime"],
                    y=buys["effective_eur"],
                    mode="markers",
                    name="Achat",
                    marker=dict(
                        symbol="triangle-up", size=14, color="#27ae60",
                        line=dict(color="white", width=1),
                    ),
                    customdata=buys[["quantity_abs"]].values,
                    hovertemplate=(
                        "<b>Achat</b><br>%{x|%d/%m/%Y}<br>"
                        "%{customdata[0]:.0f} × %{y:.2f} €<extra></extra>"
                    ),
                )
            )

        if not sells.empty:
            fig.add_trace(
                go.Scatter(
                    x=sells["datetime"],
                    y=sells["effective_eur"],
                    mode="markers",
                    name="Vente",
                    marker=dict(
                        symbol="triangle-down", size=14, color="#c0392b",
                        line=dict(color="white", width=1),
                    ),
                    customdata=sells[["quantity_abs"]].values,
                    hovertemplate=(
                        "<b>Vente</b><br>%{x|%d/%m/%Y}<br>"
                        "%{customdata[0]:.0f} × %{y:.2f} €<extra></extra>"
                    ),
                )
            )

        fig.update_layout(
            title=f"{selected_product} ({ticker})",
            xaxis_title=None,
            yaxis_title="Cours en EUR",
            height=480,
            hovermode="closest",
            margin=dict(l=0, r=0, t=40, b=0),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        )
        st.plotly_chart(fig, use_container_width=True)

if not unmapped.empty:
    with st.expander(f"⚠️ {len(unmapped)} produit(s) sans ticker mappé — clique pour ajouter"):
        st.write(
            "Pour activer les sections **Cours de vie** et **Anciennes positions** sur ces "
            "produits, ajoute leur ticker Yahoo Finance ci-dessous. "
            "Cherche-le sur https://finance.yahoo.com/ avec le nom de l'action."
        )
        st.dataframe(
            unmapped[["product", "isin"]].rename(
                columns={"product": "Produit", "isin": "ISIN"}
            ),
            hide_index=True,
            use_container_width=True,
        )

        # Construction d'un libellé unique "Produit (ISIN)" pour le selectbox,
        # afin d'éviter toute ambigüité si deux ISIN partagent un nom de produit
        unmapped_labels = {
            f"{row['product']} ({row['isin']})": row["isin"]
            for _, row in unmapped.iterrows()
        }

        with st.form("add_ticker_form", clear_on_submit=False):
            col_select, col_input, col_btn = st.columns([3, 2, 1])
            selected_label = col_select.selectbox(
                "Produit non mappé",
                options=list(unmapped_labels.keys()),
            )
            ticker_input = col_input.text_input(
                "Ticker Yahoo Finance",
                placeholder="Ex: TSLA, MC.PA, DFEN.DE",
            )
            submitted = col_btn.form_submit_button(
                "Vérifier et enregistrer", type="primary"
            )

            if submitted:
                if not ticker_input.strip():
                    st.error("Saisis un ticker avant de valider.")
                else:
                    candidate = ticker_input.strip().upper()
                    target_isin = unmapped_labels[selected_label]
                    with st.spinner(f"Vérification de {candidate} sur Yahoo Finance…"):
                        valid = ticker_exists(candidate)
                    if valid:
                        save_user_mapping(target_isin, candidate)
                        st.success(
                            f"✅ {selected_label} → **{candidate}** enregistré dans "
                            f"`tickers_user.json`."
                        )
                        st.rerun()
                    else:
                        st.error(
                            f"❌ Yahoo Finance ne reconnaît pas le ticker `{candidate}`. "
                            "Vérifie l'orthographe et le suffixe (ex: `.PA`, `.DE`, `.L`) "
                            "sur https://finance.yahoo.com/."
                        )

# === Gestion des mappings personnalisés ===
user_mappings = load_user_mappings()
if user_mappings:
    with st.expander(f"⚙️ {len(user_mappings)} mapping(s) personnalisé(s) — gérer"):
        st.caption(
            "Mappings ajoutés via l'interface, stockés dans `tickers_user.json`. "
            "Ils prennent la priorité sur les mappings hardcodés (utile pour override "
            "un ticker par défaut)."
        )
        # On essaie de retrouver le nom du produit depuis les transactions
        isin_to_product = dict(zip(df["isin"], df["product"]))
        for isin, ticker in sorted(user_mappings.items()):
            product_name = isin_to_product.get(isin, "(produit non trouvé dans tes transactions)")
            col_label, col_action = st.columns([6, 1])
            col_label.markdown(
                f"**{product_name}**  \n`{isin}` → `{ticker}`"
            )
            if col_action.button("🗑 Supprimer", key=f"del_{isin}"):
                remove_user_mapping(isin)
                st.success(f"Mapping pour {isin} supprimé.")
                st.rerun()

# === Anciennes positions vs cours actuel ===
st.subheader("Anciennes positions vs cours actuel")
st.caption(
    "Comparaison informative entre ton prix de vente moyen et le cours d'aujourd'hui "
    "(en EUR). Pas un conseil d'investissement — à toi de juger ce que tu en fais."
)

# ISIN avec quantité actuelle nulle = positions complètement clôturées
holdings = df.groupby(["isin"], as_index=False)["quantity"].sum()
exited_isins = holdings.loc[holdings["quantity"].abs() < 1e-6, "isin"].tolist()

with st.spinner("Récupération des cours actuels…"):
    rows = []
    for isin in exited_isins:
        ticker = ticker_mapping.get(isin)
        if not ticker:
            continue
        product = df.loc[df["isin"] == isin, "product"].iloc[0]
        sells = df.loc[(df["isin"] == isin) & (df["quantity"] < 0)]
        if sells.empty:
            continue
        avg_sell = sells["amount_eur"].sum() / sells["quantity_abs"].sum()
        last_sell = sells["datetime"].max().date()
        current = fetch_current_price_eur(ticker)
        if current is None:
            continue
        rows.append({
            "Produit": product,
            "Ticker": ticker,
            "Date dernière vente": last_sell,
            "Prix vente moy. (€)": avg_sell,
            "Cours actuel (€)": current,
            "Variation (%)": (current - avg_sell) / avg_sell * 100,
            "Jours depuis vente": (date.today() - last_sell).days,
        })

if not rows:
    st.info("Aucune ancienne position complètement clôturée avec ticker mappé.")
else:
    comp = pd.DataFrame(rows).sort_values("Variation (%)")
    st.dataframe(
        comp,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Prix vente moy. (€)": st.column_config.NumberColumn(format="%.2f"),
            "Cours actuel (€)": st.column_config.NumberColumn(format="%.2f"),
            "Variation (%)": st.column_config.NumberColumn(format="%+.1f%%"),
        },
    )
    st.caption(
        "Tri par variation croissante : les premières lignes sont les actions "
        "qui ont le plus baissé depuis ta vente moyenne."
    )

# === Détails repliables ===
with st.expander("Détail des ventes clôturées (FIFO)"):
    if realized_period.empty:
        st.info("Pas de ventes clôturées sur cette période.")
    else:
        st.dataframe(
            realized_period[
                [
                    "sell_datetime", "product", "quantity", "avg_buy_price",
                    "sell_price", "cost_basis_eur", "pnl_eur", "pnl_pct", "holding_days",
                ]
            ].rename(
                columns={
                    "sell_datetime": "Date vente",
                    "product": "Produit",
                    "quantity": "Qté",
                    "avg_buy_price": "Prix achat moy. (€)",
                    "sell_price": "Prix vente (€)",
                    "cost_basis_eur": "Investi (€)",
                    "pnl_eur": "P&L (€)",
                    "pnl_pct": "Rendement (%)",
                    "holding_days": "Jours détenus",
                }
            ),
            use_container_width=True,
            hide_index=True,
            column_config={
                "Investi (€)": st.column_config.NumberColumn(format="%.0f"),
                "P&L (€)": st.column_config.NumberColumn(format="%+.0f"),
                "Rendement (%)": st.column_config.NumberColumn(format="%+.1f%%"),
                "Prix achat moy. (€)": st.column_config.NumberColumn(format="%.2f"),
                "Prix vente (€)": st.column_config.NumberColumn(format="%.2f"),
            },
        )

with st.expander("Toutes les transactions brutes"):
    st.dataframe(
        df_period[
            [
                "datetime", "product", "isin", "side", "quantity_abs",
                "price", "currency_price", "amount_eur", "fees_total", "net_eur",
            ]
        ],
        use_container_width=True,
        hide_index=True,
    )
