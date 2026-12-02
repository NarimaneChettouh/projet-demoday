"""
load_meteo.py — Nettoyage de la météo ERA5 (S3) et chargement dans la base Neon.

Entrée  : les CSV mensuels de S3, data/raw/era5/era5_AAAA_MM.csv (produits par extract_meteo.py)
Sortie  : deux tables PostgreSQL
            - villes             : une ligne par ville (75 villes)
            - meteo_journaliere  : une ligne par ville et par jour

Étapes :
  1. lecture de tous les CSV météo depuis S3 ;
  2. nettoyage (règles ci-dessous), avec un rapport de ce qui a été écarté ou corrigé ;
  3. contrôles de qualité avant chargement, dont la couverture : chaque ville a une ligne
     pour chaque jour de la période, et la table ne doit pas rétrécir (sinon, chargement refusé) ;
  4. chargement dans la base, dans une seule transaction :
       - villes            : insérées ou mises à jour (UPSERT) ;
       - meteo_journaliere : la table est vidée puis entièrement rechargée.
     Si une erreur survient, rien n'est modifié dans la base.

Règles de nettoyage :
  - on ne garde que les jours complets : hours_in_day == 24 et accum_hours == 24
    (le dernier jour disponible d'ERA5 est souvent incomplet) ;
  - on supprime les doublons (même ville, même jour) ;
  - on écarte les lignes dont une valeur météo est manquante ;
  - on corrige les petits débordements dus aux calculs (ex. humidité à 100,02 %) :
    humidité ramenée dans [0, 100], nuages dans [0, 1], valeurs physiques positives >= 0.

Les tables sont créées si elles n'existent pas, avec la même définition que sql/schema.sql.

Lancement, depuis la racine du repo :
    python src/load_meteo.py              # nettoyage + chargement
    python src/load_meteo.py --dry-run    # nettoyage et contrôles seulement, sans toucher à la base
"""

import argparse
import io

import pandas as pd
from sqlalchemy import text

from db_utils import connecter_db
from s3_utils import connecter_s3, lister_cles

PREFIXE_S3 = "data/raw/era5/"

COLONNES_METEO = [
    "temp_c", "temp_max_c", "rh_pct", "wind_ms", "gust_ms", "mslp_hpa",
    "pblh_m", "cloud_fraction", "precip_mm", "solar_mj_m2",
]

# Variables physiquement positives ou nulles
COLONNES_POSITIVES = ["wind_ms", "gust_ms", "pblh_m", "precip_mm", "solar_mj_m2"]

# Même définition que dans sql/schema.sql : toute modification doit être faite aux deux endroits
SQL_CREATION = """
CREATE TABLE IF NOT EXISTS villes (
    ville_id       SMALLINT PRIMARY KEY,
    nom_ville      TEXT NOT NULL,
    code_pays      CHAR(2) NOT NULL CHECK (code_pays IN ('FR', 'CH')),
    latitude       DOUBLE PRECISION NOT NULL,
    longitude      DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS meteo_journaliere (
    ville_id        SMALLINT NOT NULL REFERENCES villes (ville_id),
    date_utc        DATE     NOT NULL,
    temp_c          REAL,
    temp_max_c      REAL,
    rh_pct          REAL CHECK (rh_pct BETWEEN 0 AND 100),
    wind_ms         REAL CHECK (wind_ms >= 0),
    gust_ms         REAL CHECK (gust_ms >= 0),
    mslp_hpa        REAL,
    pblh_m          REAL CHECK (pblh_m >= 0),
    cloud_fraction  REAL CHECK (cloud_fraction BETWEEN 0 AND 1),
    precip_mm       REAL CHECK (precip_mm >= 0),
    solar_mj_m2     REAL CHECK (solar_mj_m2 >= 0),
    PRIMARY KEY (ville_id, date_utc)
);
"""

SQL_UPSERT_VILLE = """
INSERT INTO villes (ville_id, nom_ville, code_pays, latitude, longitude)
VALUES (:ville_id, :nom_ville, :code_pays, :latitude, :longitude)
ON CONFLICT (ville_id) DO UPDATE SET
    nom_ville    = EXCLUDED.nom_ville,
    code_pays    = EXCLUDED.code_pays,
    latitude     = EXCLUDED.latitude,
    longitude    = EXCLUDED.longitude;
"""


# ---------------------------------------------------------------------------
# 1. Lecture depuis S3
# ---------------------------------------------------------------------------

def lire_meteo_s3():
    """Lit tous les CSV météo de S3 et les rassemble dans un seul DataFrame."""
    s3, bucket = connecter_s3()
    cles = sorted(c for c in lister_cles(s3, bucket, PREFIXE_S3) if c.endswith(".csv"))
    if not cles:
        raise RuntimeError(f"Aucun fichier CSV trouvé dans s3://{bucket}/{PREFIXE_S3}")

    morceaux = []
    for cle in cles:
        objet = s3.get_object(Bucket=bucket, Key=cle)
        morceaux.append(pd.read_csv(io.BytesIO(objet["Body"].read())))

    meteo = pd.concat(morceaux, ignore_index=True)
    print(f"Lecture : {len(cles)} fichiers, {len(meteo)} lignes")
    return meteo


# ---------------------------------------------------------------------------
# 2. Nettoyage
# ---------------------------------------------------------------------------

def nettoyer(meteo):
    """Applique les règles de nettoyage et affiche ce qui a été écarté ou corrigé."""
    df = meteo.copy()
    df["date_utc"] = pd.to_datetime(df["date_utc"]).dt.date

    # Jours complets uniquement
    complets = (df["hours_in_day"] == 24) & (df["accum_hours"] == 24)
    print(f"Jours incomplets écartés : {(~complets).sum()}")
    df = df[complets]

    # Doublons (même ville, même jour)
    doublons = df.duplicated(subset=["id", "date_utc"])
    print(f"Doublons écartés : {doublons.sum()}")
    df = df[~doublons]

    # Valeurs manquantes
    manquantes = df[COLONNES_METEO].isna().any(axis=1)
    print(f"Lignes avec une valeur manquante écartées : {manquantes.sum()}")
    df = df[~manquantes].copy()

    # Petits débordements de calcul : on les ramène dans les bornes physiques
    corrections = {
        "rh_pct": ((df["rh_pct"] < 0) | (df["rh_pct"] > 100)).sum(),
        "cloud_fraction": ((df["cloud_fraction"] < 0) | (df["cloud_fraction"] > 1)).sum(),
    }
    df["rh_pct"] = df["rh_pct"].clip(0, 100)
    df["cloud_fraction"] = df["cloud_fraction"].clip(0, 1)
    for colonne in COLONNES_POSITIVES:
        corrections[colonne] = (df[colonne] < 0).sum()
        df[colonne] = df[colonne].clip(lower=0)
    corrigees = {c: int(n) for c, n in corrections.items() if n > 0}
    print("Valeurs ramenées dans les bornes :", corrigees if corrigees else "aucune")

    print(f"Après nettoyage : {len(df)} lignes")
    return df


def separer_tables(df):
    """Construit les deux tables à charger : villes et météo journalière."""
    villes = (
        df[["id", "cityName", "countryCode", "latitude", "longitude"]]
        .drop_duplicates(subset="id")
        .rename(columns={"id": "ville_id", "cityName": "nom_ville", "countryCode": "code_pays"})
        .sort_values("ville_id")
        .reset_index(drop=True)
    )
    meteo = (
        df[["id", "date_utc"] + COLONNES_METEO]
        .rename(columns={"id": "ville_id"})
        .sort_values(["ville_id", "date_utc"])
        .reset_index(drop=True)
    )
    return villes, meteo


# ---------------------------------------------------------------------------
# 3. Contrôles de qualité
# ---------------------------------------------------------------------------

def verifier(condition, message):
    """Lève une erreur si la condition est fausse.

    Remplace assert, qui est ignoré quand Python est lancé avec l'option -O.
    """
    if not condition:
        raise ValueError(f"Contrôle échoué : {message}")


def controler(villes, meteo):
    """Vérifie les données avant chargement. Lève une erreur si un contrôle échoue."""
    verifier(villes["ville_id"].is_unique, "identifiant de ville en double")
    verifier(set(villes["code_pays"]) <= {"FR", "CH"}, "code pays inattendu")
    verifier(not meteo.duplicated(subset=["ville_id", "date_utc"]).any(), "doublon ville/jour")
    verifier(set(meteo["ville_id"]) <= set(villes["ville_id"]), "ville inconnue dans la météo")
    verifier(meteo[COLONNES_METEO].notna().all().all(), "valeur manquante")
    verifier(meteo["rh_pct"].between(0, 100).all(), "humidité hors [0, 100]")
    verifier(meteo["cloud_fraction"].between(0, 1).all(), "couverture nuageuse hors [0, 1]")
    verifier((meteo[COLONNES_POSITIVES] >= 0).all().all(), "valeur négative")
    verifier(meteo["temp_c"].between(-50, 50).all(), "température moyenne hors [-50, 50] °C")

    # Couverture : aucune ville ni aucun jour ne doit manquer avant de remplacer la table
    par_ville = meteo.groupby("ville_id")["date_utc"].agg(["min", "max", "count"])
    verifier(par_ville["min"].nunique() == 1 and par_ville["max"].nunique() == 1,
             "les villes ne couvrent pas toutes la même période")
    jours_attendus = par_ville.apply(lambda v: (v["max"] - v["min"]).days + 1, axis=1)
    verifier((par_ville["count"] == jours_attendus).all(),
             "jour(s) manquant(s) pour au moins une ville")

    print(f"Contrôles OK : {len(villes)} villes, {len(meteo)} lignes météo, "
          f"du {meteo['date_utc'].min()} au {meteo['date_utc'].max()}, sans jour manquant")


# ---------------------------------------------------------------------------
# 4. Chargement dans la base
# ---------------------------------------------------------------------------

def charger(villes, meteo):
    """Charge les deux tables dans Neon, dans une seule transaction."""
    engine = connecter_db()

    # engine.begin() ouvre une transaction : tout est validé à la fin du bloc,
    # ou tout est annulé si une erreur survient en cours de route.
    with engine.begin() as conn:
        for instruction in SQL_CREATION.split(";"):
            if instruction.strip():
                conn.execute(text(instruction))

        # Garde-fou : la table ne doit jamais rétrécir (sinon, des fichiers manquent dans S3)
        avant = conn.execute(text("SELECT COUNT(*) FROM meteo_journaliere")).scalar()
        if len(meteo) < avant:
            raise RuntimeError(f"{len(meteo)} lignes à charger, mais {avant} déjà en base : "
                               "fichiers manquants dans S3 ? Chargement annulé.")

        conn.execute(text(SQL_UPSERT_VILLE), villes.to_dict(orient="records"))
        print(f"villes : {len(villes)} villes insérées ou mises à jour")

        conn.execute(text("DELETE FROM meteo_journaliere"))
        meteo.to_sql(
            "meteo_journaliere", conn, if_exists="append", index=False,
            method="multi", chunksize=4000,   # 4000 lignes par requête
        )
        print(f"meteo_journaliere : table vidée puis {len(meteo)} lignes chargées")

        # Vérification après chargement
        nb = conn.execute(text("SELECT COUNT(*) FROM meteo_journaliere")).scalar()
        if nb != len(meteo):
            raise RuntimeError(f"{nb} lignes en base au lieu de {len(meteo)} : chargement annulé")

    engine.dispose()
    print("Chargement terminé et validé.")


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Nettoyage et chargement de la météo ERA5 dans Neon")
    parser.add_argument("--dry-run", action="store_true",
                        help="nettoyer et contrôler sans écrire dans la base")
    args = parser.parse_args()

    meteo_brute = lire_meteo_s3()
    meteo_propre = nettoyer(meteo_brute)
    villes, meteo = separer_tables(meteo_propre)
    controler(villes, meteo)

    if args.dry_run:
        print("Mode --dry-run : aucune écriture dans la base.")
        return
    charger(villes, meteo)


if __name__ == "__main__":
    main()
