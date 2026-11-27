"""Accès Neon et transformations du dashboard (sans composants d'interface)."""

from datetime import timedelta
import os
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

# dashboard/functions.py se trouve juste sous la racine du projet.
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)


@st.cache_resource
def moteur():
    valeur = os.getenv("DATABASE_URL")
    if not valeur:
        raise RuntimeError("DATABASE_URL manquante")
    url = make_url(valeur).set(drivername="postgresql+psycopg")
    url = url.update_query_dict({"sslmode": "require"})
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=1,
        connect_args={
            "connect_timeout": 15,
            "options": "-c default_transaction_read_only=on -c statement_timeout=30000",
        },
        hide_parameters=True,
    )


@st.cache_data(ttl=300, max_entries=32)
def lire(sql, params=None):
    with moteur().connect() as connexion:
        return pd.read_sql_query(text(sql), connexion, params=params)


def charger_dimensions():
    return lire(
        "SELECT DISTINCT pays, polluant, station_code "
        "FROM public.mesures_journalieres ORDER BY pays, polluant, station_code"
    )


def charger_bornes(pays, polluant):
    bornes = lire(
        "SELECT MIN(date) AS debut, MAX(date) AS fin "
        "FROM public.mesures_journalieres WHERE pays=:pays AND polluant=:polluant",
        {"pays": pays, "polluant": polluant},
    ).iloc[0]
    return pd.Timestamp(bornes.debut).date(), pd.Timestamp(bornes.fin).date()


def charger_mesures(pays, polluant, station, debut, fin):
    params = {"pays": pays, "polluant": polluant, "debut": debut, "fin": fin}
    sql = (
        "SELECT date, station_code, samplingpoint, moyenne, nb_heures, dataset "
        "FROM public.mesures_journalieres WHERE pays=:pays AND polluant=:polluant "
        "AND date BETWEEN :debut AND :fin"
    )
    if station != "Toutes":
        sql += " AND station_code=:station"
        params["station"] = station
    return lire(sql + " ORDER BY date, station_code, samplingpoint LIMIT 50001", params)


def stations_disponibles(dimensions, pays, polluant):
    selection = dimensions[(dimensions.pays == pays) & (dimensions.polluant == polluant)]
    return sorted(selection.station_code.unique())


def debut_par_defaut(premiere, derniere):
    return max(premiere, derniere - timedelta(days=30))


def preparer_mesures(df):
    resultat = df.copy()
    resultat["date"] = pd.to_datetime(resultat["date"])
    return resultat


def serie_journaliere(df):
    return df.pivot_table(index="date", columns="station_code", values="moyenne", aggfunc="mean")


def export_csv(df):
    return df.to_csv(index=False).encode("utf-8-sig")
