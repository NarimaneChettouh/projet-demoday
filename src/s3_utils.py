"""
s3_utils.py — Fonctions communes aux scripts d'extraction pour dialoguer avec S3.

Les identifiants sont lus dans le fichier .env (jamais écrits dans le code) :
    AWS_ACCESS_KEY_ID=...
    AWS_SECRET_ACCESS_KEY=...
    AWS_DEFAULT_REGION=eu-west-3
    S3_BUCKET=air-meteo-jedha-nd
"""

import io
import os

import boto3
from botocore.exceptions import ClientError
from dotenv import find_dotenv, load_dotenv


def connecter_s3():
    """Charge le .env et renvoie (client S3, nom du bucket)."""
    load_dotenv(find_dotenv(usecwd=True))   # cherche le .env depuis le dossier de lancement, puis au-dessus (comme db_utils.py)

    bucket = os.getenv("S3_BUCKET")
    if not bucket:
        raise RuntimeError("S3_BUCKET manquant dans le fichier .env")

    s3 = boto3.client(
        "s3",
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
        region_name=os.getenv("AWS_DEFAULT_REGION"),
    )
    return s3, bucket


def existe_dans_s3(s3, bucket, cle):
    """True si le fichier `cle` existe déjà dans le bucket.

    head_object demande seulement les informations du fichier, sans le télécharger.
    """
    try:
        s3.head_object(Bucket=bucket, Key=cle)
        return True
    except ClientError as erreur:
        if erreur.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise   # autre problème (droits, réseau…) : on ne le cache pas


def lister_cles(s3, bucket, prefixe):
    """Ensemble des noms de fichiers (clés) présents sous un préfixe.

    S3 renvoie au plus 1000 clés par réponse : le "paginator" enchaîne
    les réponses automatiquement. Plus rapide que d'interroger S3 fichier par fichier.
    """
    cles = set()
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefixe):
        for objet in page.get("Contents", []):
            cles.add(objet["Key"])
    return cles


def envoyer_octets(s3, bucket, cle, contenu):
    """Envoie un contenu binaire (bytes) dans S3, sans passer par le disque."""
    s3.put_object(Bucket=bucket, Key=cle, Body=contenu)


def envoyer_dataframe_csv(s3, bucket, cle, df):
    """Envoie un DataFrame pandas dans S3, au format CSV."""
    tampon = io.StringIO()
    df.to_csv(tampon, index=False)
    envoyer_octets(s3, bucket, cle, tampon.getvalue().encode("utf-8"))
