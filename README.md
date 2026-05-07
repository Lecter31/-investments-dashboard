# 📊 Dashboard d'investissements personnel

Tableau de bord pour analyser ses placements **Degiro** (multi-marchés) et **Fortuneo PEA**, avec calculs FIFO, P&L réalisé/latent, comparaison aux indices de marché, et graphiques de cours.

## ✨ Fonctionnalités

### Page Degiro
- **Vue d'ensemble** : transactions, volumes, frais, P&L réalisé, rendement, % trades gagnants, P&L FX
- **Portefeuille actuel** : positions ouvertes, P&L latent, allocation
- **Top / Flop par action** : P&L réalisé en méthode FIFO
- **Performance par année** : P&L et rendement annuels
- **Comparaison aux marchés** : S&P 500 et CAC 40 par année
- **Cours de vie d'une action** : graphique yfinance avec marqueurs achat/vente
- **Anciennes positions vs cours actuel** : comparaison informative

### Page Fortuneo PEA
- **Vue d'ensemble** : Investi, Valorisation, P&L latent
- **Allocation** : donut chart par position
- **Détail par position** : PRU, cours actuel, P&L latent
- **Cours de vie** : graphique yfinance avec ligne PRU

## 🚀 Comment lancer (en local sur ta machine)

### Prérequis
- **Python 3.11+** ([télécharger](https://www.python.org/downloads/))
- **Git** (déjà inclus sur macOS, sinon `brew install git` ou [git-scm.com](https://git-scm.com/))

### Installation

```bash
# 1. Cloner le projet
git clone <URL_DU_REPO>
cd dashboard

# 2. Créer un environnement Python isolé
python3 -m venv .venv

# 3. Installer les dépendances
.venv/bin/pip install -r requirements.txt

# 4. Lancer le dashboard
.venv/bin/streamlit run app.py
```

Ton navigateur s'ouvre automatiquement sur `http://localhost:8501`.

## 📁 Quels fichiers déposer ?

### Pour la page Degiro
1. Connecte-toi à [Degiro](https://www.degiro.fr/)
2. Va dans **Activité → Transactions**, choisis la période, télécharge en CSV
3. Optionnel : **Portefeuille → Exporter** pour avoir le cash et les valeurs officielles

Tu peux **uploader** ces fichiers via l'interface, ou les placer dans `~/Documents/Finance/Degiro/Exports/` (ils seront détectés automatiquement).

### Pour la page Fortuneo PEA
1. Connecte-toi à [Fortuneo](https://mabanque.fortuneo.fr/)
2. Va dans **Mes comptes → PEA → Mon portefeuille → Exporter au format Excel**
3. Tu obtiens un fichier `Export_portefeuille_simple_*.xls`

Uploade-le via l'interface, ou laisse-le dans `~/Downloads/` (le plus récent sera détecté).

## 🔒 Vie privée

- Les données traitées **ne quittent jamais ta machine** (sauf appels Yahoo Finance pour les cours, qui ne transmettent que les ISIN).
- Le fichier `.gitignore` exclut tous les exports CSV/XLS/XLSX.
- Les mappings ISIN→ticker personnalisés (`tickers_user.json`) sont aussi exclus.

## 🛠️ Tech stack

- **Python 3.11+**
- **Streamlit** : framework de dashboard
- **pandas** : manipulation de données
- **plotly** : graphiques interactifs
- **yfinance** : cours boursiers historiques + indices
- **xlrd** : lecture des `.xls` Fortuneo

## 📝 Ajouter un ticker manquant

Le fichier `tickers.py` contient un mapping ISIN → ticker Yahoo Finance pour les actions courantes. Si une de tes actions n'est pas dans la liste :

1. Va dans la section **"Cours de vie d'une action"** du dashboard
2. Le panneau **"⚠️ produits sans ticker mappé"** liste les ISIN manquants
3. Cherche le ticker sur [finance.yahoo.com](https://finance.yahoo.com/) (suffixes courants : `.PA` Paris, `.DE` Xetra, `.L` Londres)
4. Saisis-le dans le formulaire → l'app valide via yfinance et sauvegarde dans `tickers_user.json`

## 📐 Architecture

```
app.py                ← page d'accueil (sélecteur de broker)
pages/
├── 1_Degiro.py      ← dashboard Degiro
└── 2_Fortuneo.py    ← dashboard Fortuneo PEA
data_loader.py        ← lecture CSV Degiro + XLS Fortuneo
kpi.py                ← calculs FIFO P&L, agrégations
prices.py             ← yfinance avec cache + conversion EUR
tickers.py            ← mapping ISIN→ticker (seed + JSON utilisateur)
```

## 🤝 Limitations connues

- Les ETF très récents (lancés après mi-2024) peuvent ne pas être encore référencés sur Yahoo Finance
- La méthode FIFO est par défaut ; si ton fisc utilise CMP (Coût Moyen Pondéré), les chiffres diffèrent légèrement
- Les corporate actions (splits, dividendes) ne sont pas explicitement gérés

## 📜 Licence

Usage personnel. Pas de garantie sur les chiffres — vérifie toujours avec ton broker pour les déclarations fiscales.
