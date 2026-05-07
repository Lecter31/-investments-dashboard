"""Page d'accueil du tableau de bord investissements.

Ce fichier sert de point d'entrée à l'app Streamlit. Les vrais dashboards
(Degiro, Fortuneo) sont dans le dossier `pages/` — Streamlit les détecte
automatiquement et affiche une barre latérale de navigation.
"""

import streamlit as st

st.set_page_config(
    page_title="Mes investissements",
    page_icon="📊",
    layout="wide",
)

st.title("📊 Mes investissements")

st.markdown(
    """
    Bienvenue sur ton tableau de bord d'investissements personnel.
    Choisis le compte que tu veux visualiser ci-dessous,
    ou utilise la **barre latérale gauche** pour naviguer entre les pages.
    """
)

st.divider()

col_degiro, col_fortuneo = st.columns(2, gap="large")

with col_degiro:
    st.subheader("🌐 Degiro")
    st.markdown(
        """
        **Compte multi-marchés** (US, Europe, Tokyo, etc.) avec historique
        complet de transactions depuis 2022.

        **Sections disponibles** :
        - Vue d'ensemble (KPI agrégés, filtre par année)
        - Portefeuille actuel (positions ouvertes, P&L latent)
        - Top / Flop par action (P&L réalisé FIFO)
        - Performance par année
        - Comparaison aux marchés (S&P 500, CAC 40)
        - Cours de vie d'une action (yfinance)
        - Anciennes positions vs cours actuel
        - FX P&L (gain/perte sur conversion EUR↔USD)
        """
    )
    if st.button("Voir le dashboard Degiro →", type="primary", use_container_width=True):
        st.switch_page("pages/1_Degiro.py")

with col_fortuneo:
    st.subheader("🇫🇷 Fortuneo PEA")
    st.markdown(
        """
        **Plan d'Épargne en Actions** (actions / ETF européens, EUR uniquement,
        avantage fiscal après 5 ans).

        **Sections disponibles** :
        - Vue d'ensemble (Investi, Valorisation, P&L latent)
        - Allocation du portefeuille (donut)
        - Détail par position (PRU, cours actuel, P&L latent)
        - Cours de vie d'une action (yfinance)
        - Comparaison au CAC 40

        ⚠️ Pas d'historique de transactions (Fortuneo n'exporte pas cette donnée),
        donc pas de P&L réalisé / FIFO.
        """
    )
    if st.button("Voir le dashboard Fortuneo →", type="primary", use_container_width=True):
        st.switch_page("pages/2_Fortuneo.py")

st.divider()

st.caption(
    "💾 Données traitées **uniquement en local** sur ta machine. "
    "Aucune transmission vers un serveur tiers (à part Yahoo Finance pour les cours)."
)
