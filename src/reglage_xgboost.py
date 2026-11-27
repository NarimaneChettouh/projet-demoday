"""
RÉGLAGE DE XGBOOST (version Neon) : tester d'autres valeurs que les nôtres, sans toucher au reste du projet.

Script AUTONOME : il lit et prépare les données lui-même dans Neon (étapes 0 à 5, identiques à Train.ipynb),
puis teste 7 réglages de XGBoost (étapes 6 à 8). Pas besoin d'avoir lancé Train.ipynb avant.

Avant de lancer : le .env à la racine du projet doit contenir DATABASE_URL=...
Les bibliothèques manquantes (sqlalchemy, psycopg, python-dotenv) sont installées automatiquement au début.

Ce qu'il NE fait PAS : il ne modifie ni resultats.csv, ni les modèles .joblib, ni les graphiques de Train.ipynb.
Ce qu'il crée (dans data/ml/) :
    reglage_xgboost.csv   l'erreur de chaque réglage, pour O3 et NO2
    reglage_xgboost.png   le graphique de comparaison (nos réglages actuels en orange)

Règle importante : on ne regarde JAMAIS l'année de test (la dernière, 2025).
On apprend sur 2013 → 2023 et on vérifie sur 2024. Sinon on choisirait les réglages en "voyant" l'examen final.

Méthode : on change UN SEUL réglage à la fois par rapport aux nôtres, pour savoir lequel fait la différence.
Durée : 7 réglages × 2 polluants = 14 entraînements, compter 10 à 30 minutes.

Lancement (dans le terminal, depuis la racine du projet) :
    python src/reglage_xgboost.py
"""



# ─────────────────────────────────────────────────────────────
# ÉTAPE 0. INSTALLER CE QU'IL FAUT POUR LIRE NEON (SI BESOIN)
# Vérifie que sqlalchemy (parler à une base de données), psycopg (le « pilote » PostgreSQL, Neon est une base PostgreSQL) et python-dotenv (lire le .env) sont installés, et installe seulement ceux qui manquent. Si une installation échoue, lance à la main : pip install sqlalchemy "psycopg[binary]" python-dotenv
# ─────────────────────────────────────────────────────────────

import importlib.util, subprocess, sys

# (nom à installer, nom à importer) : on n'installe que ce qui manque, dans le Python qui lance ce script
for paquet, module in [("sqlalchemy", "sqlalchemy"), ("psycopg[binary]", "psycopg"), ("python-dotenv", "dotenv")]:
    if importlib.util.find_spec(module) is None:
        print("Installation de", paquet, "...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", paquet])
    else:
        print(paquet, ": déjà installé")


# ─────────────────────────────────────────────────────────────
# ÉTAPE 0 BIS. IMPORTS, CONNEXION À NEON ET PARAMÈTRES
# ─────────────────────────────────────────────────────────────

import os                                                   # dossiers

import joblib                                               # sauvegarder un modèle dans un fichier
import matplotlib.pyplot as plt                             # graphiques
import numpy as np                                          # calculs sur des tableaux de nombres
import pandas as pd                                         # tableaux de données
from dotenv import find_dotenv, load_dotenv                 # lire le fichier .env
from sklearn.linear_model import LinearRegression          # modèle simple, sert de base de comparaison
from sklearn.metrics import mean_absolute_error, r2_score  # mesures de qualité d'un modèle
from sqlalchemy import create_engine                       # se connecter à une base de données
from xgboost import XGBRegressor                           # modèle à base d'arbres, plus puissant

# Connexion à Neon, même méthode que src/db_utils.py : l'adresse est lue dans le .env, jamais écrite ici
fichier_env = find_dotenv(usecwd=True)                      # cherche le .env ici, puis dans les dossiers au-dessus
load_dotenv(fichier_env)
url = os.getenv("DATABASE_URL")
if not url:
    raise RuntimeError("DATABASE_URL manquant dans le fichier .env")
moteur = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))   # pilote psycopg (version 3)

RACINE = os.path.dirname(fichier_env)                       # dossier du projet (là où se trouve le .env)
DOSSIER_SORTIE = os.path.join(RACINE, "data", "ml")         # où enregistrer les résultats (data/ est exclu de git)

DISTANCE_MAX_KM = 20        # station à moins de 20 km de sa ville météo
FIN = "2026-01-01"          # on s'arrête avant 2026 : seulement les données vérifiées (2013-2025)

METEO = ["temp_c", "temp_max_c", "rh_pct", "wind_ms", "mslp_hpa", "pblh_m",
         "gust_ms", "cloud_fraction", "precip_mm", "solar_mj_m2"]
CALENDRIER = ["mois", "jour_semaine", "week_end"]

os.makedirs(DOSSIER_SORTIE, exist_ok=True)   # crée le dossier de sortie s'il n'existe pas
print("Projet :", RACINE)
print("Résultats dans :", DOSSIER_SORTIE)


# ─────────────────────────────────────────────────────────────
# ÉTAPE 1. CHARGER LA POLLUTION DEPUIS NEON (AVEC LE TYPE DE STATION ET LA VILLE MÉTÉO)
# Une seule requête SQL relie les mesures à leur station : on récupère d'un coup la pollution, le type de station, la zone et la ville météo. Ça remplace l'ancien fichier points_stations_villes.csv.
# Le chargement peut prendre une à quelques minutes (environ 2 millions de lignes à télécharger).
# ─────────────────────────────────────────────────────────────

requete_pollution = f"""
SELECT m.station_code, m.code_pays, m.polluant, m.date, m.moyenne, m.max_moyenne_glissante_8h,
       s.type_station, s.zone, s.ville_id
FROM mesures_journalieres AS m
JOIN stations AS s ON s.station_code = m.station_code   -- relie chaque mesure à sa station
WHERE s.distance_ville_km <= {DISTANCE_MAX_KM}          -- station proche de sa ville météo
  AND m.date < '{FIN}'                                  -- données vérifiées seulement (2013-2025)
"""
pollution = pd.read_sql(requete_pollution, moteur)

pollution["date"] = pd.to_datetime(pollution["date"])       # la base renvoie des dates "texte" → vraies dates

# CIBLE = la valeur que le modèle doit prédire, rangée dans UNE colonne pour les 2 polluants.
# On prend l'indicateur officiel de chaque polluant (celui des seuils santé de l'OMS) :
#   - NO2 : "moyenne" = la moyenne du jour
#   - O3  : "max_moyenne_glissante_8h" = le pire moment de la journée, en moyenne sur 8 heures d'affilée
pollution["cible"] = pollution["moyenne"]                                            # NO2 : la moyenne du jour
est_o3 = pollution["polluant"] == "O3"                                                # True sur les lignes O3
pollution.loc[est_o3, "cible"] = pollution.loc[est_o3, "max_moyenne_glissante_8h"]   # O3 : le max sur 8 h

# Jours sans cible (ex. O3 sans max sur 8 h : pas assez d'heures mesurées ce jour-là) : rien à apprendre → retirés
sans_cible = pollution["cible"].isna().sum()
pollution = pollution.dropna(subset=["cible"])
print("Jours retirés car sans valeur à prédire :", sans_cible)

# Stations avec moins d'un an de mesures pour un polluant : trop peu pour apprendre → retirées
avant = len(pollution)
jours_par_station = pollution.groupby(["station_code", "polluant"])["date"].transform("size")
pollution = pollution[jours_par_station >= 365]

print("Pollution :", len(pollution), "lignes (", avant - len(pollution), "retirées : moins d'un an de mesures )")
print(pollution["station_code"].nunique(), "stations, du", pollution["date"].min().date(), "au", pollution["date"].max().date())


# ─────────────────────────────────────────────────────────────
# ÉTAPE 2. CHARGER LA MÉTÉO DEPUIS NEON (ET CALCULER LA MÉTÉO DE LA VEILLE)
# ─────────────────────────────────────────────────────────────

meteo = pd.read_sql(f"SELECT * FROM meteo_journaliere WHERE date_utc < '{FIN}'", moteur)
# Un seul changement de nom : date_utc → date, pour pouvoir coller la météo sur la pollution du même jour.
# (Les deux sont des jours UTC dans Neon, c'est bien le même jour.)
meteo = meteo.rename(columns={"date_utc": "date"})
meteo["date"] = pd.to_datetime(meteo["date"])

# Météo de la veille (pour la v4) : pour chaque ville, on décale chaque variable d'un jour.
# Ça permet au modèle de voir si le temps CHANGE (ex. le vent se lève → la pollution baisse par rapport à hier).
meteo = meteo.sort_values(["ville_id", "date"])                  # trier par ville puis par date avant de décaler
METEO_VEILLE = []
for variable in ["temp_max_c", "wind_ms", "pblh_m", "precip_mm", "solar_mj_m2"]:
    meteo[variable + "_veille"] = meteo.groupby("ville_id")[variable].shift(1)   # shift(1) = valeur du jour précédent
    METEO_VEILLE.append(variable + "_veille")

print("Météo :", len(meteo), "lignes,", meteo["ville_id"].nunique(), "villes, du", meteo["date"].min().date(), "au", meteo["date"].max().date())


# ─────────────────────────────────────────────────────────────
# ÉTAPE 3. RÉUNIR POLLUTION ET MÉTÉO
# Jointure sur la ville et le jour : seuls les jours où on a la pollution et la météo sont gardés.
# Cette cellule repart de pollution à chaque fois : on peut la relancer sans risque.
# ─────────────────────────────────────────────────────────────

table = pollution.merge(meteo[["ville_id", "date"] + METEO + METEO_VEILLE], on=["ville_id", "date"])
print("Après jointure météo :", len(table), "lignes,", table["station_code"].nunique(), "stations,",
      "du", table["date"].min().date(), "au", table["date"].max().date())


# ─────────────────────────────────────────────────────────────
# ÉTAPE 4. PRÉPARER LES VARIABLES
# ─────────────────────────────────────────────────────────────

# Une ligne par station : si une station a 2 capteurs pour le même polluant, on fait leur moyenne
cles = ["station_code", "polluant", "date", "code_pays", "type_station", "zone", "ville_id"] + METEO + METEO_VEILLE
table = table.groupby(cles, as_index=False, dropna=False)["cible"].mean()     # dropna=False : garde les lignes même si une "veille" est vide

# Calendrier, tiré de la date
table["mois"] = table["date"].dt.month                         # 1 à 12
table["jour_semaine"] = table["date"].dt.dayofweek             # 0 = lundi … 6 = dimanche
table["week_end"] = (table["jour_semaine"] >= 5).astype(int)    # 1 = samedi ou dimanche

# Pollution de la veille : on décale les dates d'un jour et on recolle sur station + polluant + date
veille = table[["station_code", "polluant", "date", "cible"]].copy()
veille["date"] = veille["date"] + pd.Timedelta(days=1)        # la mesure du 1er devient la "veille" du 2
veille = veille.rename(columns={"cible": "veille"})
table = table.merge(veille, on=["station_code", "polluant", "date"], how="left")   # left = garde tout, veille vide si absente

# Variables texte → colonnes 0/1 (one-hot) : ex. type_station_traffic = 1 pour une station trafic
categories = pd.get_dummies(table[["type_station", "zone", "code_pays"]], dtype=int)
table = pd.concat([table, categories], axis=1)
CAT = list(categories.columns)

# Les 4 versions du modèle : chacune ajoute des variables à la précédente
VERSIONS = {
    "v1 météo": METEO,
    "v2 + calendrier + station": METEO + CALENDRIER + CAT,
    "v3 + pollution de la veille": METEO + CALENDRIER + CAT + ["veille"],
    "v4 + météo de la veille": METEO + CALENDRIER + CAT + ["veille"] + METEO_VEILLE,
}



# ─────────────────────────────────────────────────────────────
# ÉTAPE 5. SÉPARER ENTRAÎNEMENT ET TEST DANS LE TEMPS
# On apprend sur toutes les années sauf la dernière, et on teste sur la dernière.
# (Pas de mélange au hasard : sinon le modèle "verrait" la veille et le lendemain du jour testé.)
# ─────────────────────────────────────────────────────────────

derniere_annee = table["date"].dt.year.max()
train = table[table["date"].dt.year < derniere_annee]
test = table[table["date"].dt.year == derniere_annee]
print(f"\nEntraînement : {train['date'].min().date()} → {train['date'].max().date()} ({len(train)} lignes)")
print(f"Test         : {test['date'].min().date()} → {test['date'].max().date()} ({len(test)} lignes)")


# ─────────────────────────────────────────────────────────────
# ÉTAPE 6. PRÉPARER L'ANNÉE DE VALIDATION ET LES RÉGLAGES À ESSAYER
# On coupe l'entraînement en deux : on apprend sur le début, on vérifie sur la dernière année d'entraînement. L'année de test (test) n'est jamais utilisée ici.
# ─────────────────────────────────────────────────────────────

annee_validation = derniere_annee - 1                                     # ex. 2024 si le test est 2025
appris = train[train["date"].dt.year < annee_validation]                  # ex. 2013 à 2023
validation = train[train["date"].dt.year == annee_validation]             # ex. 2024
variables_v4 = VERSIONS["v4 + météo de la veille"]                        # on règle le modèle final (v4)
print(f"Apprendre : {appris['date'].min().date()} → {appris['date'].max().date()}")
print(f"Vérifier  : {validation['date'].min().date()} → {validation['date'].max().date()}")

# Chaque réglage = nos valeurs actuelles avec UN seul changement (sauf "XGBoost par défaut")
REGLAGES = {
    "nos réglages actuels":         dict(n_estimators=500,  learning_rate=0.05, max_depth=6, subsample=0.8, colsample_bytree=0.8),
    "XGBoost par défaut":           dict(n_estimators=100,  learning_rate=0.3,  max_depth=6, subsample=1.0, colsample_bytree=1.0),
    "arbres moins profonds (4)":    dict(n_estimators=500,  learning_rate=0.05, max_depth=4, subsample=0.8, colsample_bytree=0.8),
    "arbres plus profonds (8)":     dict(n_estimators=500,  learning_rate=0.05, max_depth=8, subsample=0.8, colsample_bytree=0.8),
    "pas plus grand (0,1)":         dict(n_estimators=500,  learning_rate=0.1,  max_depth=6, subsample=0.8, colsample_bytree=0.8),
    "plus d'arbres (1000)":         dict(n_estimators=1000, learning_rate=0.05, max_depth=6, subsample=0.8, colsample_bytree=0.8),
    "sans hasard (100 % vu)":       dict(n_estimators=500,  learning_rate=0.05, max_depth=6, subsample=1.0, colsample_bytree=1.0),
}


# ─────────────────────────────────────────────────────────────
# ÉTAPE 7. ENTRAÎNER CHAQUE RÉGLAGE ET NOTER L'ERREUR SUR L'ANNÉE DE VALIDATION
# C'est l'étape la plus longue. Chaque ligne affichée = un modèle terminé.
# ─────────────────────────────────────────────────────────────

essais = []   # le carnet de notes du réglage

for polluant in ["O3", "NO2"]:
    a = appris[appris["polluant"] == polluant].dropna(subset=variables_v4)          # apprendre, sans lignes incomplètes
    b = validation[validation["polluant"] == polluant].dropna(subset=variables_v4)  # vérifier, sans lignes incomplètes
    for nom_reglage, valeurs in REGLAGES.items():
        modele = XGBRegressor(**valeurs, random_state=42)                 # ** = "déballe" le dictionnaire en réglages
        modele.fit(a[variables_v4], a["cible"])                           # apprentissage
        mae = mean_absolute_error(b["cible"], modele.predict(b[variables_v4]))     # erreur moyenne en µg/m³
        essais.append({"polluant": polluant, "reglage": nom_reglage, "MAE_validation": round(mae, 3)})
        print(f"{polluant:4s} {nom_reglage:28s} MAE = {mae:5.2f} µg/m³")


# ─────────────────────────────────────────────────────────────
# ÉTAPE 8. COMPARER ET ENREGISTRER
# - si nos réglages sont parmi les meilleurs, ou à moins de 0,1 µg/m³ du meilleur : nos choix sont validés, on garde tout tel quel ;
# - si un autre réglage est nettement meilleur : c'est à l'équipe de décider de le reprendre dans Train.ipynb (outil nouveau_modele, étape 6.0).
# ─────────────────────────────────────────────────────────────

essais = pd.DataFrame(essais)
essais.to_csv(os.path.join(DOSSIER_SORTIE, "reglage_xgboost.csv"), index=False)

fig, axes = plt.subplots(1, 2, figsize=(14, 5))                           # O3 à gauche, NO2 à droite
for ax, polluant in zip(axes, ["O3", "NO2"]):
    e = essais[essais["polluant"] == polluant].sort_values("MAE_validation", ascending=False)   # le meilleur en haut
    couleurs = ["#f47230" if r == "nos réglages actuels" else "#257de0" for r in e["reglage"]]  # nous en orange
    ax.barh(e["reglage"], e["MAE_validation"], color=couleurs)
    for y, valeur in enumerate(e["MAE_validation"]):
        ax.text(valeur, y, f" {valeur:.2f}", va="center")                 # la valeur au bout de chaque barre
    ax.set_xlim(0, e["MAE_validation"].max() * 1.15)
    ax.set_title(f"{polluant} : erreur sur l'année {annee_validation} selon le réglage")
    ax.set_xlabel("Erreur moyenne (MAE, µg/m³)")
plt.tight_layout()
plt.savefig(os.path.join(DOSSIER_SORTIE, "reglage_xgboost.png"), dpi=150)
plt.close()   # graphique enregistré en .png

print("Enregistré dans", DOSSIER_SORTIE, ": reglage_xgboost.csv et reglage_xgboost.png")
print("\nClassement (du meilleur au moins bon) :")
print(essais.sort_values(["polluant", "MAE_validation"]).to_string(index=False))
