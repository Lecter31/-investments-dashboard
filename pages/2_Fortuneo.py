"""Dashboard Fortuneo PEA.

Format d'entrée: export Excel "Portefeuille simple" depuis Fortuneo.
Pas d'historique de transactions, donc pas de P&L réalisé / FIFO.
On se base sur le PRU (prix de revient unitaire) et le cours actuel
pour calculer le P&L latent.
"""

from datetime import date
from pathlib import Path
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from data_loader import load_fortuneo_portfolio
from prices import fetch_history_eur, ticker_exists
from tickers import (
    get_ticker_mapping,
    load_user_mappings,
    remove_user_mapping,
    save_user_mapping,
)

st.set_page_config(page_title="Fortuneo PEA", page_icon="🇫🇷", layout="wide")
st.title("🇫🇷 Fortuneo PEA")


# === Helpers ==================================================================

DEFAULT_PATHS = [
    Path.home() / "Documents/Finance/Fortuneo/portfolio.xls",
]
DOWNLOADS_GLOB_PATTERN = "Export_portefeuille_simple_*.xls"


def fmt_eur(value: float, with_sign: bool = False) -> str:
    if pd.isna(value):
        return "n/a"
    fmt = f"{value:+,.0f} €" if with_sign else f"{value:,.0f} €"
    return fmt.replace(",", " ")


def find_latest_fortuneo_export() -> Path | None:
    """Cherche un fichier Fortuneo: d'abord les chemins par défaut, puis dans Downloads."""
    for path in DEFAULT_PATHS:
        if path.exists() and path.is_file():
            return path
    downloads = Path.home() / "Downloads"
    if downloads.exists():
        candidates = sorted(
            downloads.glob(DOWNLOADS_GLOB_PATTERN),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if candidates:
            return candidates[0]
    return None


# === Chargement des données ===================================================

uploaded = st.file_uploader(
    "Dépose ton export Fortuneo (Export_portefeuille_simple_*.xls)",
    type=["xls"],
)

source = None
positions = pd.DataFrame()
account_label = None

try:
    if uploaded is not None:
        positions, account_label = load_fortuneo_portfolio(uploaded)
        source = f"fichier uploadé ({uploaded.name})"
    else:
        default = find_latest_fortuneo_export()
        if default is not None:
            positions, account_label = load_fortuneo_portfolio(default)
            source = f"fichier détecté ({default})"
except ValueError as e:
    st.error(f"❌ Impossible de lire le fichier Fortuneo : {e}")
    st.stop()

if positions.empty:
    st.info(
        "Dépose ton export Fortuneo pour commencer. "
        "Tu peux aussi le placer dans `~/Documents/Finance/Fortuneo/portfolio.xls` "
        "ou simplement le laisser dans `~/Downloads/` (le plus récent sera détecté)."
    )
    st.stop()

st.caption(f"Source : {source}")
if account_label:
    st.caption(f"Compte : **{account_label}**")


# === Vue d'ensemble ============================================================

st.subheader("Vue d'ensemble")

total_invested = positions["cost_basis_eur"].sum()
total_value = positions["current_value_eur"].sum()
total_pnl = positions["unrealized_pnl"].sum()
pnl_pct = (total_pnl / total_invested * 100) if total_invested else 0
nb_positions = len(positions)

c1, c2, c3, c4 = st.columns(4)
c1.metric(
    "Investi (PRU × Qté)",
    fmt_eur(total_invested),
    help="Somme des prix de revient × quantités. C'est ton capital engagé sur ces positions.",
)
c2.metric("Valorisation actuelle", fmt_eur(total_value))
c3.metric(
    "P&L latent",
    fmt_eur(total_pnl, with_sign=True),
    delta=f"{pnl_pct:+.2f}%",
    help="Valorisation − Investi. Tant que tu n'as pas vendu, ce P&L n'est pas encaissé.",
)
c4.metric("Nombre de positions", nb_positions)


# === Allocation (donut) =======================================================

st.subheader("Allocation du portefeuille")

pie_df = positions[["product", "current_value_eur", "unrealized_pnl", "unrealized_pnl_pct"]].copy()
pie_df["hover_value"] = pie_df["current_value_eur"].apply(fmt_eur)
pie_df["hover_pct"] = (
    pie_df["current_value_eur"] / pie_df["current_value_eur"].sum() * 100
).apply(lambda v: f"{v:.2f}%")
pie_df["hover_pnl"] = pie_df["unrealized_pnl"].apply(lambda v: fmt_eur(v, with_sign=True))
pie_df["hover_pnl_pct"] = pie_df["unrealized_pnl_pct"].apply(lambda v: f"{v*100:+.2f}%")
pie_df["hover_text"] = pie_df.apply(
    lambda row: (
        f"<b>{row['product']}</b><br>"
        f"Valeur: {row['hover_value']}<br>"
        f"Allocation: {row['hover_pct']}<br>"
        f"P&L latent: {row['hover_pnl']} ({row['hover_pnl_pct']})"
    ),
    axis=1,
)

fig_pie = px.pie(
    pie_df.sort_values("current_value_eur", ascending=False),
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
fig_pie.update_layout(height=420, margin=dict(l=0, r=0, t=20, b=0), showlegend=False)
st.plotly_chart(fig_pie, use_container_width=True)


# === Détail des positions ====================================================

st.subheader("Détail par position")

table = positions[
    [
        "product",
        "isin",
        "quantity",
        "avg_buy_price",
        "current_price",
        "cost_basis_eur",
        "current_value_eur",
        "unrealized_pnl",
        "unrealized_pnl_pct",
    ]
].rename(
    columns={
        "product": "Produit",
        "isin": "ISIN",
        "quantity": "Qté",
        "avg_buy_price": "PRU (€)",
        "current_price": "Cours actuel (€)",
        "cost_basis_eur": "Investi (€)",
        "current_value_eur": "Valeur (€)",
        "unrealized_pnl": "P&L latent (€)",
        "unrealized_pnl_pct": "P&L latent (%)",
    }
).copy()
# Le pourcentage Fortuneo est déjà sous forme décimale (0.0952 = 9.52%)
table["P&L latent (%)"] = table["P&L latent (%)"] * 100
table = table.sort_values("Valeur (€)", ascending=False)

st.dataframe(
    table,
    use_container_width=True,
    hide_index=True,
    column_config={
        "Qté": st.column_config.NumberColumn(format="%.0f"),
        "PRU (€)": st.column_config.NumberColumn(format="%.2f"),
        "Cours actuel (€)": st.column_config.NumberColumn(format="%.2f"),
        "Investi (€)": st.column_config.NumberColumn(format="%.0f"),
        "Valeur (€)": st.column_config.NumberColumn(format="%.0f"),
        "P&L latent (€)": st.column_config.NumberColumn(format="%+.0f"),
        "P&L latent (%)": st.column_config.NumberColumn(format="%+.2f%%"),
    },
)


# === Cours de vie ============================================================

st.subheader("Cours de vie d'une action")
st.caption(
    "Cours convertis en EUR via les taux FX historiques. "
    "Une ligne horizontale grise marque ton PRU pour visualiser ton point d'entrée moyen."
)

ticker_mapping = get_ticker_mapping()
positions_with_ticker = positions[positions["isin"].isin(ticker_mapping.keys())]
positions_unmapped = positions[~positions["isin"].isin(ticker_mapping.keys())]

if positions_with_ticker.empty:
    st.info("Aucun produit avec ticker mappé.")
else:
    label_to_isin = dict(zip(positions_with_ticker["product"], positions_with_ticker["isin"]))
    selected_product = st.selectbox(
        "Produit",
        options=list(label_to_isin.keys()),
        key="fortuneo_product_select",
    )
    selected_isin = label_to_isin[selected_product]
    ticker = ticker_mapping[selected_isin]

    pos_row = positions_with_ticker[positions_with_ticker["isin"] == selected_isin].iloc[0]
    pru = float(pos_row["avg_buy_price"])

    # Pour le PEA, on n'a pas de date d'achat → on remonte 1 an en arrière par défaut
    # (assez pour voir le contexte sans surcharger yfinance)
    end_date = date.today()
    start_date = date(end_date.year - 1, end_date.month, end_date.day)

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
                "https://finance.yahoo.com/."
            )
            with st.form(f"override_form_fortuneo_{selected_isin}", clear_on_submit=False):
                col_input, col_btn = st.columns([3, 1])
                new_ticker = col_input.text_input(
                    "Nouveau ticker",
                    placeholder="Ex: GUARD.PA, ALO.PA",
                    label_visibility="collapsed",
                )
                submitted = col_btn.form_submit_button("Vérifier et override", type="primary")
                if submitted:
                    if not new_ticker.strip():
                        st.error("Saisis un ticker avant de valider.")
                    else:
                        candidate = new_ticker.strip().upper()
                        with st.spinner(f"Vérification de {candidate}…"):
                            valid = ticker_exists(candidate)
                        if valid:
                            save_user_mapping(selected_isin, candidate)
                            st.success(f"✅ {selected_product} → **{candidate}** enregistré.")
                            st.rerun()
                        else:
                            st.error(f"❌ Yahoo Finance ne reconnaît pas `{candidate}`.")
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

        # Ligne horizontale au PRU
        fig.add_hline(
            y=pru,
            line=dict(color="#7f8c8d", width=1.5, dash="dash"),
            annotation_text=f"PRU {pru:.2f} €",
            annotation_position="top right",
            annotation_font=dict(size=11, color="#7f8c8d"),
        )

        # Marqueur "cours actuel" (gauche/droite selon position vs PRU)
        last_close = float(hist["Close"].iloc[-1])
        last_date = hist.index[-1]
        marker_color = "#27ae60" if last_close >= pru else "#c0392b"
        fig.add_trace(
            go.Scatter(
                x=[last_date],
                y=[last_close],
                mode="markers+text",
                marker=dict(symbol="circle", size=12, color=marker_color, line=dict(color="white", width=1)),
                text=[f"{last_close:.2f} €"],
                textposition="top center",
                textfont=dict(size=11, color=marker_color, weight="bold"),
                name="Cours actuel",
                hovertemplate="<b>Cours actuel</b><br>%{x|%d/%m/%Y}<br>%{y:.2f} €<extra></extra>",
            )
        )

        fig.update_layout(
            title=f"{selected_product} ({ticker}) — sur 1 an",
            xaxis_title=None,
            yaxis_title="Cours en EUR",
            height=480,
            hovermode="closest",
            margin=dict(l=0, r=0, t=40, b=0),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        )
        st.plotly_chart(fig, use_container_width=True)

        # Statistiques rapides
        period_change = (last_close - float(hist["Close"].iloc[0])) / float(hist["Close"].iloc[0]) * 100
        vs_pru = (last_close - pru) / pru * 100
        s1, s2, s3 = st.columns(3)
        s1.metric("Cours actuel", f"{last_close:.2f} €")
        s2.metric("Variation 1 an", f"{period_change:+.2f}%")
        s3.metric(
            "Vs ton PRU",
            f"{vs_pru:+.2f}%",
            help=f"Ton PRU : {pru:.2f} €. (+) signifie que tu es en plus-value latente.",
        )


# === Produits sans ticker mappé (formulaire d'ajout) ==========================

if not positions_unmapped.empty:
    with st.expander(
        f"⚠️ {len(positions_unmapped)} produit(s) sans ticker mappé — clique pour ajouter"
    ):
        st.write(
            "Pour activer la section **Cours de vie** sur ces produits, "
            "ajoute leur ticker Yahoo Finance ci-dessous."
        )
        st.dataframe(
            positions_unmapped[["product", "isin"]].rename(
                columns={"product": "Produit", "isin": "ISIN"}
            ),
            hide_index=True,
            use_container_width=True,
        )

        unmapped_labels = {
            f"{row['product']} ({row['isin']})": row["isin"]
            for _, row in positions_unmapped.iterrows()
        }
        with st.form("fortuneo_add_ticker", clear_on_submit=False):
            col_select, col_input, col_btn = st.columns([3, 2, 1])
            selected_label = col_select.selectbox(
                "Produit non mappé",
                options=list(unmapped_labels.keys()),
            )
            ticker_input = col_input.text_input(
                "Ticker Yahoo Finance",
                placeholder="Ex: GUARD.PA",
            )
            submitted = col_btn.form_submit_button("Vérifier et enregistrer", type="primary")

            if submitted:
                if not ticker_input.strip():
                    st.error("Saisis un ticker avant de valider.")
                else:
                    candidate = ticker_input.strip().upper()
                    target_isin = unmapped_labels[selected_label]
                    with st.spinner(f"Vérification de {candidate}…"):
                        valid = ticker_exists(candidate)
                    if valid:
                        save_user_mapping(target_isin, candidate)
                        st.success(f"✅ {selected_label} → **{candidate}** enregistré.")
                        st.rerun()
                    else:
                        st.error(f"❌ Yahoo Finance ne reconnaît pas `{candidate}`.")


# === Mappings personnalisés (gestion) =========================================

user_mappings = load_user_mappings()
if user_mappings:
    with st.expander(f"⚙️ {len(user_mappings)} mapping(s) personnalisé(s) — gérer"):
        st.caption(
            "Mappings ajoutés via l'interface (partagés entre les pages Degiro et Fortuneo)."
        )
        # Recherche du nom du produit dans les positions Fortuneo
        isin_to_product = dict(zip(positions["isin"], positions["product"]))
        for isin, ticker_v in sorted(user_mappings.items()):
            product_name = isin_to_product.get(isin, "(produit non trouvé sur cette page)")
            col_label, col_action = st.columns([6, 1])
            col_label.markdown(f"**{product_name}**  \n`{isin}` → `{ticker_v}`")
            if col_action.button("🗑 Supprimer", key=f"fortuneo_del_{isin}"):
                remove_user_mapping(isin)
                st.success(f"Mapping pour {isin} supprimé.")
                st.rerun()
