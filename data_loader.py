"""Lecture et nettoyage du CSV de transactions Degiro.

Le CSV exporté par Degiro a un format un peu particulier:
- nombres au format français ("1092,00" au lieu de "1092.00")
- dates au format JJ-MM-AAAA
- 3 colonnes sans nom dans l'en-tête (2 devises, 1 ID ordre parent)
- parfois des "lignes fantômes" qui sont la suite d'un nom de produit long
"""

from pathlib import Path
import pandas as pd

# Colonnes nommées par Degiro qu'on s'attend à trouver. Si l'une manque,
# on lève une erreur claire plutôt que de planter plus loin sans contexte.
REQUIRED_COLUMNS = [
    "Date", "Heure", "Produit", "Code ISIN",
    "Place boursière sectionnée", "Lieu d'exécution",
    "Quantité", "Cours", "Montant devise locale",
    "Montant EUR", "Taux de change",
    "Frais conversion AutoFX", "Frais de courtage et/ou de parties",
    "Montant négocié EUR", "ID Ordre",
]

RENAME_FR_TO_EN = {
    "Date": "date_str",
    "Heure": "time_str",
    "Produit": "product",
    "Code ISIN": "isin",
    "Place boursière sectionnée": "exchange",
    "Lieu d'exécution": "venue",
    "Quantité": "quantity",
    "Cours": "price",
    "Montant devise locale": "amount_local",
    "Montant EUR": "amount_eur",
    "Taux de change": "fx_rate",
    "Frais conversion AutoFX": "fee_fx",
    "Frais de courtage et/ou de parties": "fee_brokerage",
    "Montant négocié EUR": "net_eur",
    "ID Ordre": "order_id_main",
}


def _read_csv(csv_path: str | Path) -> pd.DataFrame:
    """Lit un CSV Degiro depuis un chemin ou un upload Streamlit.

    Degiro exporte normalement en séparateur virgule, avec nombres français
    entre guillemets. `sep=None` + moteur python rend la lecture plus tolérante
    si un futur export utilise `;` comme séparateur.
    """
    try:
        df = pd.read_csv(csv_path, decimal=",", sep=None, engine="python")
    except Exception as exc:
        raise ValueError(f"Impossible de parser le fichier CSV : {exc}") from exc

    df.columns = [str(c).strip() for c in df.columns]
    return df


def _coerce_number(series: pd.Series) -> pd.Series:
    """Convertit une colonne numérique Degiro en float, même si pandas l'a lue en texte."""
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce")

    cleaned = (
        series.astype("string")
        .str.strip()
        .str.replace("\u202f", "", regex=False)
        .str.replace(" ", "", regex=False)
        .str.replace(",", ".", regex=False)
    )
    return pd.to_numeric(cleaned, errors="coerce")


def _coerce_required_numbers(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    for col in columns:
        if col in df.columns:
            df[col] = _coerce_number(df[col])
    return df


def load_transactions(csv_path: str | Path) -> pd.DataFrame:
    """Charge le CSV Degiro et retourne un DataFrame propre, trié par date.

    Lève ValueError avec un message explicite si le format d'export Degiro
    a changé (colonnes manquantes, etc.).
    """
    df = _read_csv(csv_path)

    # 1. Validation: vérifier que toutes les colonnes attendues sont présentes
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            "Le format du CSV Degiro semble avoir changé. "
            f"Colonnes manquantes : {missing}. "
            f"Colonnes trouvées : {list(df.columns)}"
        )

    # 2. Identifier les colonnes "fantômes" par leur POSITION relative aux
    # colonnes connues (plus robuste que des positions hardcodées).
    cols = list(df.columns)
    auto_renames = {}

    # La colonne juste après "Cours" est la devise du cours
    cours_idx = cols.index("Cours")
    if cours_idx + 1 < len(cols) and cols[cours_idx + 1].startswith("Unnamed"):
        auto_renames[cols[cours_idx + 1]] = "currency_price"

    # La colonne juste après "Montant devise locale" est la devise du montant local
    local_idx = cols.index("Montant devise locale")
    if local_idx + 1 < len(cols) and cols[local_idx + 1].startswith("Unnamed"):
        auto_renames[cols[local_idx + 1]] = "currency_local"

    # La dernière colonne sans nom est l'ID Ordre parent (exécutions multiples)
    for c in cols:
        if c.startswith("Unnamed") and c not in auto_renames:
            auto_renames[c] = "order_id_parent"
            break

    df = df.rename(columns={**auto_renames, **RENAME_FR_TO_EN})

    df = _coerce_required_numbers(
        df,
        [
            "quantity",
            "price",
            "amount_local",
            "amount_eur",
            "fx_rate",
            "fee_fx",
            "fee_brokerage",
            "net_eur",
        ],
    )

    # 3. Nettoyage: supprimer les lignes fantômes (continuation de nom long)
    before_drop = len(df)
    df = df.dropna(subset=["date_str", "quantity", "net_eur"]).reset_index(drop=True)
    df.attrs["dropped_rows"] = before_drop - len(df)

    if df.empty:
        raise ValueError(
            "Aucune transaction valide trouvée. Vérifie que le fichier exporté est bien "
            "l'export 'Transactions' de Degiro."
        )

    # 4. Coalesce des deux colonnes ID
    if "order_id_parent" in df.columns:
        df["order_id"] = df["order_id_main"].fillna(df["order_id_parent"])
        df = df.drop(columns=["order_id_main", "order_id_parent"])
    else:
        df["order_id"] = df["order_id_main"]
        df = df.drop(columns=["order_id_main"])

    # 5. Date + Heure -> un seul datetime
    df["datetime"] = pd.to_datetime(
        df["date_str"] + " " + df["time_str"],
        format="%d-%m-%Y %H:%M",
        errors="coerce",
    )
    invalid_dates = df["datetime"].isna()
    if invalid_dates.any():
        sample = df.loc[invalid_dates, ["date_str", "time_str", "product"]].head(3).to_dict("records")
        raise ValueError(
            "Certaines dates du CSV sont illisibles. "
            f"Exemples : {sample}. Format attendu : JJ-MM-AAAA HH:MM."
        )

    # 6. Frais et taux parfois vides (transactions EUR-EUR sans FX)
    df["fee_fx"] = df["fee_fx"].fillna(0.0)
    df["fee_brokerage"] = df["fee_brokerage"].fillna(0.0)
    df["fx_rate"] = df["fx_rate"].fillna(1.0)

    # 7. Champs dérivés utiles partout dans l'app
    df["side"] = df["quantity"].apply(lambda q: "Achat" if q > 0 else "Vente")
    df["quantity_abs"] = df["quantity"].abs()
    df["fees_total"] = df["fee_fx"].abs() + df["fee_brokerage"].abs()

    critical_nulls = df[["quantity", "net_eur", "amount_eur", "amount_local"]].isna().sum()
    bad_cols = critical_nulls[critical_nulls > 0]
    if not bad_cols.empty:
        raise ValueError(
            "Certaines colonnes numériques essentielles contiennent des valeurs illisibles : "
            f"{bad_cols.to_dict()}."
        )

    df = df.sort_values("datetime").reset_index(drop=True)
    return df


PORTFOLIO_REQUIRED = ["Produit", "Quantité", "Clôture", "Devise", "Montant en EUR"]


def load_portfolio(csv_path: str | Path) -> tuple[pd.DataFrame, float]:
    """Charge l'export Degiro Portfolio.csv.

    Retourne (positions_df, cash_eur):
      - positions_df: une ligne par titre détenu (isin, product, quantity, close_local, currency, value_eur)
      - cash_eur: solde de cash en EUR (ligne CASH du CSV)
    """
    df = _read_csv(csv_path)

    missing = [c for c in PORTFOLIO_REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(
            "Le format du Portfolio.csv Degiro semble avoir changé. "
            f"Colonnes manquantes : {missing}. Trouvées : {list(df.columns)}"
        )

    rename = {
        "Produit": "product",
        "Ticker/ISIN": "isin",
        "Quantité": "quantity",
        "Clôture": "close_local",
        "Devise": "currency",
        "Montant en EUR": "value_eur",
    }
    df = df.rename(columns=rename)

    df = _coerce_required_numbers(
        df,
        ["quantity", "close_local", "value_eur"],
    )

    # Colonne sans nom entre Devise et Montant en EUR = montant en devise locale
    cols = list(df.columns)
    devise_idx = cols.index("currency")
    if devise_idx + 1 < len(cols) and cols[devise_idx + 1].startswith("Unnamed"):
        df = df.rename(columns={cols[devise_idx + 1]: "value_local"})
        df["value_local"] = _coerce_number(df["value_local"])

    # La ligne CASH n'a pas d'ISIN. On l'isole.
    has_isin = df["isin"].notna() & (df["isin"].astype(str).str.strip() != "")
    cash_rows = df.loc[~has_isin]
    cash_eur = float(cash_rows["value_eur"].sum()) if not cash_rows.empty else 0.0

    positions = df.loc[has_isin].copy().reset_index(drop=True)
    positions["isin"] = positions["isin"].astype(str).str.strip()
    positions["product"] = positions["product"].astype(str).str.strip()
    positions["currency"] = positions["currency"].astype(str).str.strip()

    invalid_positions = positions[
        positions[["quantity", "close_local", "value_eur"]].isna().any(axis=1)
    ]
    if not invalid_positions.empty:
        sample = invalid_positions[["product", "isin"]].head(3).to_dict("records")
        raise ValueError(
            "Certaines positions du Portfolio.csv ont une quantité, un cours ou une valeur illisible. "
            f"Exemples : {sample}."
        )

    return positions, cash_eur


# === Fortuneo (PEA) ============================================================

FORTUNEO_RENAME = {
    "Libellé": "product",
    "Cours": "current_price",
    "Dev": "currency",
    "Var/Veille": "daily_var",
    "Qté": "quantity",
    "PRU": "avg_buy_price",
    "Valorisation": "current_value_eur",
    "+/- values": "unrealized_pnl",
    "+/- values (%)": "unrealized_pnl_pct",
    "Poids": "weight",
    "ISIN": "isin",
}

FORTUNEO_REQUIRED = ["Libellé", "Cours", "Qté", "PRU", "Valorisation", "+/- values", "ISIN"]


def load_fortuneo_portfolio(xls_path: str | Path) -> tuple[pd.DataFrame, str | None]:
    """Charge un export Fortuneo Excel (Export_portefeuille_simple_*.xls).

    Le fichier a un format particulier:
      - 3 lignes de métadonnées en haut (numéro de compte, libellé, date)
      - Une ligne vide
      - Puis la ligne d'en-tête (qui commence par 'Libellé')
      - Puis les positions

    Retourne (positions, account_label):
      - positions: DataFrame avec product, isin, quantity, avg_buy_price (PRU),
        current_price, currency, current_value_eur, unrealized_pnl,
        unrealized_pnl_pct, weight, cost_basis_eur (calculé = quantity × PRU)
      - account_label: nom du compte si présent (ex: "PEA M PIERRE ALEXANDRE")
    """
    try:
        raw = pd.read_excel(xls_path, engine="xlrd", header=None)
    except ImportError as exc:
        raise ValueError(
            "La bibliothèque `xlrd` n'est pas installée — nécessaire pour les .xls Fortuneo. "
            "Installe-la avec `pip install xlrd`."
        ) from exc
    except Exception as exc:
        raise ValueError(f"Impossible de lire le fichier Excel Fortuneo : {exc}") from exc

    # 1. Détection dynamique de la ligne d'en-tête (cellule contenant "Libellé")
    header_idx = None
    for i in range(min(len(raw), 20)):
        cell = raw.iloc[i, 0]
        if pd.notna(cell) and str(cell).strip() == "Libellé":
            header_idx = i
            break
    if header_idx is None:
        raise ValueError(
            "Format Fortuneo non reconnu : ligne d'en-tête 'Libellé' introuvable. "
            "Vérifie que c'est bien un export 'Portefeuille simple' depuis Fortuneo."
        )

    # 2. Récupération du libellé de compte (ligne 1, entre parenthèses dans le format Fortuneo)
    account_label = None
    if len(raw) > 1 and pd.notna(raw.iloc[1, 0]):
        account_label = str(raw.iloc[1, 0]).strip(" ()").strip()

    # 3. Relecture avec le bon header
    df = pd.read_excel(xls_path, engine="xlrd", skiprows=header_idx, header=0)
    df.columns = [str(c).strip() for c in df.columns]

    missing = [c for c in FORTUNEO_REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(
            "Le format du fichier Fortuneo semble avoir changé. "
            f"Colonnes manquantes : {missing}. Trouvées : {list(df.columns)}"
        )

    df = df.rename(columns=FORTUNEO_RENAME)

    # Coercion numérique défensive (Fortuneo utilise des floats, mais sécurité)
    df = _coerce_required_numbers(
        df,
        [
            "quantity",
            "current_price",
            "avg_buy_price",
            "current_value_eur",
            "unrealized_pnl",
            "unrealized_pnl_pct",
            "weight",
            "daily_var",
        ],
    )

    # Suppression des lignes sans données critiques (lignes vides de fin, etc.)
    df = df.dropna(subset=["product", "isin", "quantity", "avg_buy_price"]).reset_index(drop=True)

    # Strip strings
    for col in ("product", "isin", "currency"):
        if col in df.columns:
            df[col] = df[col].astype(str).str.strip()

    # cost_basis = quantité × PRU (équivalent du cost basis FIFO chez Degiro)
    df["cost_basis_eur"] = df["quantity"] * df["avg_buy_price"]

    if df.empty:
        raise ValueError(
            "Aucune position valide trouvée dans le fichier Fortuneo. "
            "Vérifie le contenu de l'export."
        )

    return df, account_label
