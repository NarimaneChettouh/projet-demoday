"""
extract_eea.py — Mesures de qualité de l'air (NO2 et O3, France et Suisse) → S3.

Source : service de téléchargement de l'Agence européenne pour l'environnement (EEA)
         https://eeadmz1-downloads-webapp.azurewebsites.net/
Les mesures sont fournies sous forme d'un fichier parquet par point de mesure
(une station × un polluant), contenant tout l'historique de ce point.

Fonctionnement :
  1. on demande à l'API EEA la liste des URL des fichiers parquet (pays × polluants) ;
  2. on regarde quels fichiers sont déjà dans S3 ;
  3. on télécharge et on envoie uniquement les fichiers manquants.

Destination S3 : data/raw/<PAYS>/<point_de_mesure>.parquet   (ex. data/raw/FR/SPO-FR01016_8.parquet)

LIMITE CONNUE : un fichier déjà présent dans S3 n'est pas retéléchargé, même si l'EEA
y a ajouté de nouvelles mesures depuis. Pour forcer la mise à jour, mettre FORCER = True.

Lancement, depuis la racine du repo :
    python src/extract_eea.py
"""

import time

import requests

from s3_utils import connecter_s3, envoyer_octets, lister_cles

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

API_URLS = "https://eeadmz1-downloads-api-appservice.azurewebsites.net/ParquetFile/urls"

PAYS = ["FR", "CH"]

# L'API identifie les polluants par leur adresse dans le vocabulaire officiel de l'EEA
POLLUANTS = {
    "NO2": "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/8",
    "O3": "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/7",
}

# Jeu de données EEA :
#   2 = données vérifiées (E1a, validées par les pays, avec environ un an de décalage)
#   1 = données récentes non vérifiées (E2a, mises à jour en continu)
# À faire correspondre avec le choix fait sur le portail pour ParquetFilesUrls.csv.
DATASET = 2

PREFIXE_S3 = "data/raw/"
FORCER = False         # True = retélécharger aussi les fichiers déjà présents
NB_ESSAIS = 3          # tentatives par fichier avant abandon


# ---------------------------------------------------------------------------
# Fonctions
# ---------------------------------------------------------------------------

def demander_urls(pays):
    """Demande à l'API EEA la liste des URL des fichiers parquet pour un pays."""
    requete = {
        "countries": [pays],
        "cities": [],
        "pollutants": list(POLLUANTS.values()),
        "dataset": DATASET,
        "source": "API",
    }
    reponse = requests.post(API_URLS, json=requete, timeout=120)
    reponse.raise_for_status()

    # La réponse est un texte, une URL par ligne (avec une ligne d'en-tête) :
    # on ne garde que les lignes qui sont des adresses web.
    lignes = (ligne.strip() for ligne in reponse.text.splitlines())
    return sorted({ligne for ligne in lignes if ligne.startswith("http")})


def cle_s3_depuis_url(url):
    """.../FR/SPO-FR01016_8.parquet  →  data/raw/FR/SPO-FR01016_8.parquet"""
    morceaux = url.split("/")
    pays = morceaux[-2]
    nom_fichier = morceaux[-1]
    return f"{PREFIXE_S3}{pays}/{nom_fichier}"


def telecharger_et_envoyer(s3, bucket, url, cle):
    """Télécharge un fichier parquet et l'envoie dans S3, avec quelques tentatives."""
    for essai in range(1, NB_ESSAIS + 1):
        try:
            reponse = requests.get(url, timeout=120)
            reponse.raise_for_status()
            envoyer_octets(s3, bucket, cle, reponse.content)
            return True
        except Exception as erreur:
            print(f"  Essai {essai}/{NB_ESSAIS} échoué pour {cle} → {erreur}")
            if essai < NB_ESSAIS:
                time.sleep(5 * essai)   # on attend un peu plus à chaque essai
    return False


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------

def main():
    s3, bucket = connecter_s3()

    # 1. Liste des fichiers disponibles à l'EEA
    urls = []
    for pays in PAYS:
        urls_pays = demander_urls(pays)
        print(f"{pays} : {len(urls_pays)} fichiers disponibles à l'EEA")
        urls.extend(urls_pays)

    # 2. Fichiers déjà présents dans S3 (une seule requête de liste par pays)
    deja_la = set()
    for pays in PAYS:
        deja_la |= lister_cles(s3, bucket, f"{PREFIXE_S3}{pays}/")
    print(len(deja_la), "fichiers déjà présents dans S3")

    # 3. Téléchargement des fichiers manquants
    a_faire = [(url, cle_s3_depuis_url(url)) for url in urls]
    if not FORCER:
        a_faire = [(url, cle) for url, cle in a_faire if cle not in deja_la]
    print(len(a_faire), "fichiers à télécharger")

    echecs = []
    for numero, (url, cle) in enumerate(a_faire, start=1):
        if numero % 50 == 0:
            print(f"  {numero} / {len(a_faire)}")
        if not telecharger_et_envoyer(s3, bucket, url, cle):
            echecs.append(cle)

    # 4. Bilan
    print(f"Terminé : {len(a_faire) - len(echecs)} fichier(s) envoyé(s), {len(echecs)} échec(s).")
    for cle in echecs:
        print("  Échec :", cle)
    if echecs:
        print("Relancer le script pour retenter les fichiers en échec.")


if __name__ == "__main__":
    main()
