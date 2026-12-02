"""
extract_meteo.py — Météo historique ERA5 (Google Earth Engine) → S3.

Source : collection ECMWF/ERA5/HOURLY (réanalyse météo de l'ECMWF), via Google Earth Engine.
Pour chaque ville de la liste VILLES et chaque jour (jour UTC), le script calcule des
indicateurs météo journaliers, puis envoie un fichier CSV par mois dans S3 :
    data/raw/era5/era5_AAAA_MM.csv

Les calculs sont faits sur les serveurs de Google, par tranches de 7 jours
(au-delà, Earth Engine renvoie "Too many concurrent aggregations").

Idempotent : un mois complet déjà présent dans S3 est sauté, s'il contient bien
tous ses jours pour toutes les villes (sinon, il est réextrait).
Le mois en cours (incomplet) est toujours ré-extrait et remplacé.

En cas d'échec (après toutes les tentatives), le script se termine avec le code 1 :
le workflow GitHub Actions s'arrête alors avant le chargement dans la base.

Prérequis :
    - un projet Google Cloud enregistré pour Earth Engine (usage non commercial) ;
    - une authentification Earth Engine faite une fois sur la machine
      (dans un notebook : ee.Authenticate(auth_mode="notebook")) ;
    - ou, pour un lancement automatique (GitHub Actions) : GEE_SERVICE_ACCOUNT_KEY
      dans le .env ou les secrets, avec le contenu JSON de la clé d'un compte de service ;
    - dans le .env : GEE_PROJECT=<id du projet>, plus les variables AWS (voir s3_utils.py).

Lancement, depuis la racine du repo :
    python src/extract_meteo.py
"""

import io
import json
import os
import sys
import time
from datetime import date, datetime, timedelta

import ee
import pandas as pd

from s3_utils import connecter_s3, envoyer_dataframe_csv, lister_cles


# ---------------------------------------------------------------------------
# 1. Configuration
# ---------------------------------------------------------------------------

ANNEE_DEBUT = 2013
PREFIXE_S3 = "data/raw/era5/"
ECHELLE_M = 27830          # taille d'une maille ERA5 (0.25°) en mètres
NB_ESSAIS = 3              # nombre de tentatives par mois avant abandon
JOURS_PAR_REQUETE = 7      # taille des tranches envoyées à Earth Engine (limite de calcul)

# Villes de France métropolitaine et de Suisse (DOM-TOM exclus volontairement :
# climat tropical trop différent de la métropole pour un même modèle).
# La Corse n'a pas de ville dans la liste : ses stations sont donc hors périmètre.
VILLES = [
    {"id": 1, "country": "CH", "city": "Zürich (greater city)", "lat": 47.3744489, "lon": 8.5410422},
    {"id": 2, "country": "CH", "city": "Basel (greater city)", "lat": 47.5581077, "lon": 7.5878261},
    {"id": 3, "country": "CH", "city": "St. Gallen", "lat": 47.425618, "lon": 9.3762397},
    {"id": 4, "country": "CH", "city": "Bern (greater city)", "lat": 46.9484742, "lon": 7.4521749},
    {"id": 5, "country": "CH", "city": "Lausanne (greater city)", "lat": 46.5218269, "lon": 6.6327025},
    {"id": 6, "country": "CH", "city": "Genève (greater city)", "lat": 46.2017559, "lon": 6.1466014},
    {"id": 7, "country": "CH", "city": "Winterthur", "lat": 47.4991723, "lon": 8.7291498},
    {"id": 8, "country": "CH", "city": "Lugano (greater city)", "lat": 46.0038007, "lon": 8.9512275},
    {"id": 9, "country": "CH", "city": "Luzern (greater city)", "lat": 47.052144, "lon": 8.3058123},
    {"id": 10, "country": "FR", "city": "Metz", "lat": 49.1196964, "lon": 6.1763552},
    {"id": 11, "country": "FR", "city": "Martigues", "lat": 43.4057279, "lon": 5.0548176},
    {"id": 12, "country": "FR", "city": "Marseille", "lat": 43.2963986, "lon": 5.3777888},
    {"id": 13, "country": "FR", "city": "Aix-en-Provence", "lat": 43.5298424, "lon": 5.4474738},
    {"id": 14, "country": "FR", "city": "Toulon", "lat": 43.1257311, "lon": 5.9304919},
    {"id": 15, "country": "FR", "city": "Avignon", "lat": 43.9492493, "lon": 4.8059012},
    {"id": 16, "country": "FR", "city": "Paris (greater city)", "lat": 48.8588897, "lon": 2.320041},
    {"id": 17, "country": "FR", "city": "Mantes en Yvelines", "lat": 48.9891971, "lon": 1.7140683},
    {"id": 18, "country": "FR", "city": "Melun", "lat": 48.539927, "lon": 2.6608169},
    {"id": 19, "country": "FR", "city": "Le Havre", "lat": 49.4938975, "lon": 0.1079732},
    {"id": 20, "country": "FR", "city": "Valenciennes", "lat": 50.3579317, "lon": 3.5234846},
    {"id": 21, "country": "FR", "city": "Clermont-Ferrand", "lat": 45.7774551, "lon": 3.0819427},
    {"id": 22, "country": "FR", "city": "Perpignan", "lat": 42.6985304, "lon": 2.8953121},
    {"id": 23, "country": "FR", "city": "Poitiers", "lat": 46.5802596, "lon": 0.340196},
    {"id": 24, "country": "FR", "city": "La Rochelle", "lat": 46.159732, "lon": -1.1515951},
    {"id": 25, "country": "FR", "city": "Dunkerque", "lat": 51.0347708, "lon": 2.3772525},
    {"id": 26, "country": "FR", "city": "Calais", "lat": 50.9524769, "lon": 1.8538446},
    {"id": 27, "country": "FR", "city": "Boulogne-sur-Mer", "lat": 50.7259985, "lon": 1.6118771},
    {"id": 28, "country": "FR", "city": "Lille", "lat": 50.6365654, "lon": 3.0635282},
    {"id": 29, "country": "FR", "city": "Toulouse", "lat": 43.6044638, "lon": 1.4442433},
    {"id": 30, "country": "FR", "city": "Reims", "lat": 49.2577886, "lon": 4.031926},
    {"id": 31, "country": "FR", "city": "Troyes", "lat": 48.2971626, "lon": 4.0746257},
    {"id": 32, "country": "FR", "city": "Grenoble", "lat": 45.1875602, "lon": 5.7357819},
    {"id": 33, "country": "FR", "city": "Strasbourg", "lat": 48.584614, "lon": 7.7507127},
    {"id": 34, "country": "FR", "city": "Colmar", "lat": 48.0777517, "lon": 7.3579641},
    {"id": 35, "country": "FR", "city": "Mulhouse", "lat": 47.7467233, "lon": 7.3389937},
    {"id": 36, "country": "FR", "city": "Creil", "lat": 49.2607914, "lon": 2.4733771},
    {"id": 37, "country": "FR", "city": "Saint-Quentin", "lat": 49.8465253, "lon": 3.2876843},
    {"id": 38, "country": "FR", "city": "Amiens", "lat": 49.8941708, "lon": 2.2956951},
    {"id": 39, "country": "FR", "city": "Rennes", "lat": 48.1113387, "lon": -1.6800198},
    {"id": 40, "country": "FR", "city": "Brest", "lat": 48.3912324, "lon": -4.4851141},
    {"id": 41, "country": "FR", "city": "Lorient", "lat": 47.7477336, "lon": -3.3660907},
    {"id": 42, "country": "FR", "city": "Saint-Brieuc", "lat": 48.5141134, "lon": -2.7603283},
    {"id": 43, "country": "FR", "city": "Lyon", "lat": 45.7578137, "lon": 4.8320114},
    {"id": 44, "country": "FR", "city": "Caen", "lat": 49.1813403, "lon": -0.3635615},
    {"id": 45, "country": "FR", "city": "Cherbourg", "lat": 49.6425343, "lon": -1.6249565},
    {"id": 46, "country": "FR", "city": "Le Mans", "lat": 48.0073849, "lon": 0.1967849},
    {"id": 47, "country": "FR", "city": "Saint-Nazaire", "lat": 47.2733517, "lon": -2.2138905},
    {"id": 48, "country": "FR", "city": "Nantes", "lat": 47.2186371, "lon": -1.5541362},
    {"id": 49, "country": "FR", "city": "Angers", "lat": 47.4739884, "lon": -0.5515588},
    {"id": 50, "country": "FR", "city": "Nice", "lat": 43.7009358, "lon": 7.2683912},
    {"id": 51, "country": "FR", "city": "Rouen", "lat": 49.4404591, "lon": 1.0939658},
    {"id": 52, "country": "FR", "city": "Dijon", "lat": 47.3215806, "lon": 5.0414701},
    {"id": 53, "country": "FR", "city": "Arras", "lat": 50.291048, "lon": 2.7772211},
    {"id": 54, "country": "FR", "city": "Lens-Lievin", "lat": 50.4291723, "lon": 2.8319805},
    {"id": 55, "country": "FR", "city": "Roanne", "lat": 46.0345572, "lon": 4.0729178},
    {"id": 56, "country": "FR", "city": "Saint-Etienne", "lat": 45.4401467, "lon": 4.3873058},
    {"id": 57, "country": "FR", "city": "Nancy", "lat": 48.6937223, "lon": 6.1834097},
    {"id": 58, "country": "FR", "city": "Bordeaux", "lat": 44.841225, "lon": -0.5800364},
    {"id": 59, "country": "FR", "city": "Pau", "lat": 43.2957547, "lon": -0.3685668},
    {"id": 60, "country": "FR", "city": "Bayonne", "lat": 43.4945144, "lon": -1.4736657},
    {"id": 61, "country": "FR", "city": "Chambéry", "lat": 45.5662672, "lon": 5.9203636},
    {"id": 62, "country": "FR", "city": "Annemasse", "lat": 46.1934005, "lon": 6.2341093},
    {"id": 63, "country": "FR", "city": "Orléans", "lat": 47.9027336, "lon": 1.9086066},
    {"id": 64, "country": "FR", "city": "Tours", "lat": 47.3900474, "lon": 0.6889268},
    {"id": 65, "country": "FR", "city": "Bourges", "lat": 47.0811658, "lon": 2.399125},
    {"id": 66, "country": "FR", "city": "Limoges", "lat": 45.8354243, "lon": 1.2644847},
    {"id": 67, "country": "FR", "city": "Valence", "lat": 44.9332277, "lon": 4.8920811},
    # id 68 à 72 (Les Abymes, Saint-Denis, Fort-de-France, Cayenne, Mamoudzou) : DOM-TOM exclus
    {"id": 73, "country": "FR", "city": "Besançon", "lat": 47.2380222, "lon": 6.0243622},
    {"id": 74, "country": "FR", "city": "Belfort", "lat": 47.6379599, "lon": 6.8628942},
    {"id": 75, "country": "FR", "city": "Fréjus", "lat": 43.4330308, "lon": 6.7360182},
    {"id": 76, "country": "FR", "city": "Douai", "lat": 50.3675677, "lon": 3.0804641},
    {"id": 77, "country": "FR", "city": "Montpellier", "lat": 43.6112422, "lon": 3.8767337},
    {"id": 78, "country": "FR", "city": "Nîmes", "lat": 43.8374249, "lon": 4.3600687},
    {"id": 79, "country": "FR", "city": "Annecy", "lat": 45.8992348, "lon": 6.1288847},
    {"id": 80, "country": "FR", "city": "Chartres", "lat": 48.4438601, "lon": 1.4881434},
]

# Colonnes du CSV final, dans cet ordre
COLONNES = [
    "id", "countryCode", "cityName", "latitude", "longitude", "date_utc",
    "temp_c", "temp_max_c", "rh_pct", "wind_ms", "mslp_hpa", "pblh_m",
    "gust_ms", "cloud_fraction", "precip_mm", "solar_mj_m2",
    "hours_in_day", "accum_hours",
]


# ---------------------------------------------------------------------------
# 2. Connexion à Earth Engine
# ---------------------------------------------------------------------------

def connecter_earth_engine():
    """Initialise Earth Engine avec le projet Google Cloud indiqué dans le .env.

    Deux modes d'authentification :
      - GEE_SERVICE_ACCOUNT_KEY renseignée (GitHub Actions) : compte de service,
        à partir du contenu JSON de sa clé ;
      - sinon (PC d'un membre de l'équipe) : jeton créé une fois par ee.Authenticate.
    """
    projet = os.getenv("GEE_PROJECT")
    if not projet:
        raise RuntimeError("GEE_PROJECT manquant dans le fichier .env")

    cle = os.getenv("GEE_SERVICE_ACCOUNT_KEY")
    try:
        if cle:
            email = json.loads(cle)["client_email"]   # l'adresse du compte est dans la clé
            identifiants = ee.ServiceAccountCredentials(email, key_data=cle)
            ee.Initialize(identifiants, project=projet)
        else:
            ee.Initialize(project=projet)
    except Exception as erreur:
        if cle:
            message = ("Connexion à Earth Engine impossible avec le compte de service : "
                       "clé invalide, ou rôles manquants dans le projet Google Cloud ?")
        else:
            message = ("Connexion à Earth Engine impossible. Authentification à refaire ? "
                       "(dans un notebook : ee.Authenticate(auth_mode=\"notebook\"))")
        raise RuntimeError(message) from erreur


# ---------------------------------------------------------------------------
# 3. Calculs Earth Engine (exécutés côté serveur Google)
# ---------------------------------------------------------------------------

def collection_villes():
    """Transforme la liste VILLES en FeatureCollection de points."""
    features = [
        ee.Feature(
            ee.Geometry.Point([v["lon"], v["lat"]]),
            {
                "id": v["id"],
                "countryCode": v["country"],
                "cityName": v["city"],
                "latitude": v["lat"],
                "longitude": v["lon"],
            },
        )
        for v in VILLES
    ]
    return ee.FeatureCollection(features)


def image_journaliere(horaire, jour):
    """Une image multi-bandes avec les indicateurs météo d'un jour UTC."""
    jour = ee.Date(jour)
    lendemain = jour.advance(1, "day")

    # Variables instantanées : les 24 images de 00:00 à 23:00 UTC
    inst = horaire.filterDate(jour, lendemain)

    # Variables cumulées (pluie, rayonnement) : ERA5 les attribue à l'heure
    # qui SE TERMINE au timestamp → 01:00 du jour à 00:00 du lendemain
    cumul = horaire.filterDate(jour.advance(1, "hour"), lendemain.advance(1, "hour"))

    def enrichir(im):
        t = im.select("temperature_2m").subtract(273.15)
        td = im.select("dewpoint_temperature_2m").subtract(273.15)
        # Humidité relative à partir du point de rosée (formule de Magnus)
        rh = td.expression(
            "100 * exp(17.625 * d / (243.04 + d) - 17.625 * t / (243.04 + t))",
            {"d": td, "t": t},
        ).rename("rh_pct")
        # Vitesse du vent à partir des composantes u et v
        vent = (
            im.select("u_component_of_wind_10m").pow(2)
            .add(im.select("v_component_of_wind_10m").pow(2))
            .sqrt()
            .rename("wind_ms")
        )
        return im.addBands(rh).addBands(vent)

    enrichi = inst.map(enrichir)

    return ee.Image.cat([
        enrichi.select("temperature_2m").mean().subtract(273.15).rename("temp_c"),
        enrichi.select("temperature_2m").max().subtract(273.15).rename("temp_max_c"),
        enrichi.select("rh_pct").mean().rename("rh_pct"),
        enrichi.select("wind_ms").mean().rename("wind_ms"),
        enrichi.select("mean_sea_level_pressure").mean().divide(100).rename("mslp_hpa"),
        enrichi.select("boundary_layer_height").mean().rename("pblh_m"),
        enrichi.select("instantaneous_10m_wind_gust").max().rename("gust_ms"),
        enrichi.select("total_cloud_cover").mean().rename("cloud_fraction"),
        cumul.select("total_precipitation").sum().multiply(1000).max(0).rename("precip_mm"),
        cumul.select("surface_solar_radiation_downwards").sum().divide(1e6).rename("solar_mj_m2"),
        ee.Image.constant(inst.size()).rename("hours_in_day"),
        ee.Image.constant(cumul.size()).rename("accum_hours"),
    ])


def table_periode(horaire, points, debut, fin):
    """FeatureCollection : une ligne par ville et par jour, de debut (inclus) à fin (exclu)."""
    debut = ee.Date(debut)
    fin = ee.Date(fin)
    decalages = ee.List.sequence(0, fin.difference(debut, "day").subtract(1))

    def un_jour(decalage):
        jour = debut.advance(decalage, "day")
        echantillon = image_journaliere(horaire, jour).sampleRegions(
            collection=points,
            properties=["id", "countryCode", "cityName", "latitude", "longitude"],
            scale=ECHELLE_M,
            geometries=False,
            tileScale=4,
        )
        return echantillon.map(lambda f: f.set("date_utc", jour.format("YYYY-MM-dd")))

    return ee.FeatureCollection(decalages.map(un_jour)).flatten()


def dernier_jour_complet(horaire):
    """Date (exclue) de fin : minuit UTC du dernier jour disponible, qui peut être incomplet."""
    derniere = ee.Date(horaire.sort("system:time_start", False).first().get("system:time_start"))
    texte = derniere.format("YYYY-MM-dd").getInfo()   # getInfo() : rapatrie la valeur en Python
    return datetime.strptime(texte, "%Y-%m-%d").date()


# ---------------------------------------------------------------------------
# 4. Découpage en mois
# ---------------------------------------------------------------------------

def liste_des_mois(annee_debut, fin_exclue):
    """Liste de (debut, fin, complet) pour chaque mois jusqu'à fin_exclue."""
    mois = []
    debut = date(annee_debut, 1, 1)
    while debut < fin_exclue:
        if debut.month == 12:
            fin_mois = date(debut.year + 1, 1, 1)
        else:
            fin_mois = date(debut.year, debut.month + 1, 1)
        fin = min(fin_mois, fin_exclue)
        mois.append((debut, fin, fin == fin_mois))
        debut = fin_mois
    return mois


def fichier_complet(s3, bucket, cle, dernier_jour):
    """True si le CSV mensuel déjà présent dans S3 est complet :
    tous les jours du mois, pour toutes les villes.
    
    Un mois extrait alors qu'il était en cours reste incomplet dans S3 :
    sans ce contrôle, il serait sauté pour toujours une fois le mois terminé.
    """
    objet = s3.get_object(Bucket=bucket, Key=cle)
    dates = pd.read_csv(io.BytesIO(objet["Body"].read()), usecols=["date_utc"])["date_utc"]
    # Dernier jour présent, et une ligne par ville et par jour (ex. 75 × 30 pour novembre)
    return dates.max() == dernier_jour.isoformat() and len(dates) == len(VILLES) * dernier_jour.day


def extraire_mois(horaire, points, debut, fin):
    """Calcule un mois sur Earth Engine, par tranches de JOURS_PAR_REQUETE jours,
    et rapatrie le tout dans un seul DataFrame.

    Pourquoi des tranches ? Un mois entier en une seule requête dépasse la limite
    d'Earth Engine ("Too many concurrent aggregations"). 7 jours passent sans problème.
    """
    morceaux = []
    tranche_debut = debut
    while tranche_debut < fin:
        tranche_fin = min(tranche_debut + timedelta(days=JOURS_PAR_REQUETE), fin)
        table = table_periode(horaire, points, tranche_debut.isoformat(), tranche_fin.isoformat())
        morceaux.append(ee.data.computeFeatures({
            "expression": table,
            "fileFormat": "PANDAS_DATAFRAME",
        }))
        tranche_debut = tranche_fin
    df = pd.concat(morceaux, ignore_index=True)
    return df.reindex(columns=COLONNES).sort_values(["date_utc", "id"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# 5. Programme principal
# ---------------------------------------------------------------------------

def main():
    s3, bucket = connecter_s3()          # charge aussi le .env
    connecter_earth_engine()

    horaire = ee.ImageCollection("ECMWF/ERA5/HOURLY")
    points = collection_villes()

    fin_exclue = dernier_jour_complet(horaire)
    print("Villes :", len(VILLES))
    print("Période :", ANNEE_DEBUT, "→ dernier jour complet :", fin_exclue - timedelta(days=1))

    mois = liste_des_mois(ANNEE_DEBUT, fin_exclue)
    deja_la = lister_cles(s3, bucket, PREFIXE_S3)
    print(len(mois), "mois au total,", len(deja_la), "fichiers déjà présents dans S3")

    echecs = []
    for debut, fin, complet in mois:
        cle = f"{PREFIXE_S3}era5_{debut.year}_{debut.month:02d}.csv"

        # Mois complet déjà dans S3, avec tous ses jours et toutes ses villes → on saute
        # (le script peut être relancé sans tout refaire)
        if complet and cle in deja_la and fichier_complet(s3, bucket, cle, fin - timedelta(days=1)):
            continue

        for essai in range(1, NB_ESSAIS + 1):
            try:
                df = extraire_mois(horaire, points, debut, fin)
                envoyer_dataframe_csv(s3, bucket, cle, df)
                print(f"OK    {cle}  ({len(df)} lignes)")
                break
            except Exception as erreur:
                print(f"Essai {essai}/{NB_ESSAIS} échoué pour {cle} → {erreur}")
                if essai == NB_ESSAIS:
                    echecs.append(cle)
                else:
                    time.sleep(10 * essai)   # on attend un peu plus à chaque essai

    print("Terminé :", len(mois) - len(echecs), "mois présents,", len(echecs), "échec(s).")
    for cle in echecs:
        print("  Échec :", cle)
    if echecs:
        print("Relancer le script pour retenter les mois en échec.")
        # Code de sortie 1 : signale l'échec (GitHub Actions n'exécute alors pas le chargement)
        sys.exit(1)


if __name__ == "__main__":
    main()
