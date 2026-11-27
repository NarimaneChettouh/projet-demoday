"""
extract_metadata.py — Métadonnées des stations de mesure (Zenodo) → S3.

Source : jeu de données « EEA Air Quality In-Situ Measurement Station Data »
         https://zenodo.org/records/17085064
Fichier : EEA_stations_meta_table.parquet (code station EoI, pays, type et zone
          de station, longitude, latitude).

Le numéro d'enregistrement Zenodo (17085064) désigne une VERSION précise :
le script récupère donc toujours le même fichier, ce qui rend l'extraction reproductible.

Destination S3 : data/raw/metadata/EEA_stations_meta_table.parquet
Si le fichier est déjà dans S3, le script ne fait rien.

Lancement, depuis la racine du repo :
    python src/extract_metadata.py
"""

import requests

from s3_utils import connecter_s3, envoyer_octets, existe_dans_s3

ZENODO_RECORD = "17085064"
NOM_FICHIER = "EEA_stations_meta_table.parquet"
URL = f"https://zenodo.org/records/{ZENODO_RECORD}/files/{NOM_FICHIER}?download=1"
CLE_S3 = f"data/raw/metadata/{NOM_FICHIER}"


def main():
    s3, bucket = connecter_s3()

    # 1. Déjà présent ? On s'arrête (le script peut être relancé sans risque)
    if existe_dans_s3(s3, bucket, CLE_S3):
        print("Déjà présent dans S3 :", CLE_S3)
        return

    # 2. Téléchargement depuis Zenodo
    print("Téléchargement :", URL)
    reponse = requests.get(URL, timeout=120)
    reponse.raise_for_status()   # erreur claire si Zenodo répond 404, 500…
    contenu = reponse.content

    # 3. Contrôle : un fichier parquet commence toujours par les 4 octets "PAR1".
    #    Si ce n'est pas le cas, on a probablement reçu une page d'erreur HTML.
    if not contenu.startswith(b"PAR1"):
        raise ValueError("Le fichier reçu n'est pas un parquet valide : envoi annulé.")

    # 4. Envoi dans S3
    envoyer_octets(s3, bucket, CLE_S3, contenu)
    print(f"Envoyé dans S3 : {CLE_S3} ({len(contenu) / 1000:.1f} kB)")


if __name__ == "__main__":
    main()
