
from pathlib import Path
import os
from datetime import timedelta
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

st.set_page_config(page_title="Pollution · Neon", layout="wide")
# app.py doit être placé dans dashboard/, juste sous la racine du projet.
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
st.title("Qualité de l'air")
st.caption("Données journalières du pipeline EEA · µg/m³")

@st.cache_resource
def moteur():
    valeur = os.getenv("DATABASE_URL")
    if not valeur:
        raise RuntimeError("DATABASE_URL manquante")
    url = make_url(valeur).set(drivername="postgresql+psycopg")
    url = url.update_query_dict({"sslmode": "require"})
    return create_engine(url, pool_pre_ping=True, pool_size=2, max_overflow=1,
        connect_args={"connect_timeout": 15, "options": "-c default_transaction_read_only=on -c statement_timeout=30000"},
        hide_parameters=True)

@st.cache_data(ttl=300, max_entries=32)
def lire(sql, params=None):
    with moteur().connect() as connexion:
        return pd.read_sql_query(text(sql), connexion, params=params)

try:
    if st.sidebar.button("Actualiser"):
        lire.clear()
    dimensions = lire("SELECT DISTINCT pays, polluant, station_code FROM public.mesures_journalieres ORDER BY pays, polluant, station_code")
    if dimensions.empty:
        st.info("Aucune donnée disponible.")
        st.stop()
    pays = st.sidebar.selectbox("Pays", sorted(dimensions.pays.unique()))
    choix = dimensions[dimensions.pays == pays]
    polluant = st.sidebar.selectbox("Polluant", sorted(choix.polluant.unique()))
    stations = sorted(choix.loc[choix.polluant == polluant, "station_code"].unique())
    station = st.sidebar.selectbox("Station", ["Toutes", *stations])
    bornes = lire("SELECT MIN(date) AS debut, MAX(date) AS fin FROM public.mesures_journalieres WHERE pays=:pays AND polluant=:polluant", {"pays": pays, "polluant": polluant}).iloc[0]
    premiere, derniere = pd.Timestamp(bornes.debut).date(), pd.Timestamp(bornes.fin).date()
    periode = st.sidebar.date_input("Période", value=(max(premiere, derniere-timedelta(days=30)), derniere), min_value=premiere, max_value=derniere)
    if len(periode) != 2:
        st.info("Sélectionner le début et la fin.")
        st.stop()
    debut, fin = periode
    if (fin-debut).days > 365:
        st.warning("Limiter la période à 366 jours.")
        st.stop()
    params = {"pays": pays, "polluant": polluant, "debut": debut, "fin": fin}
    sql = "SELECT date, station_code, samplingpoint, moyenne, nb_heures, dataset FROM public.mesures_journalieres WHERE pays=:pays AND polluant=:polluant AND date BETWEEN :debut AND :fin"
    if station != "Toutes":
        sql += " AND station_code=:station"
        params["station"] = station
    df = lire(sql + " ORDER BY date, station_code, samplingpoint LIMIT 50001", params)
except Exception:
    st.error("Lecture Neon impossible. Vérifier DATABASE_URL, les droits et la table attendue.")
    st.stop()

if len(df) > 50000:
    st.warning("Plus de 50 000 lignes : réduire la période ou choisir une station.")
    st.stop()
if df.empty:
    st.info("Aucune donnée pour ces filtres.")
    st.stop()
df["date"] = pd.to_datetime(df["date"])
a, b = st.columns(2)
a.metric("Lignes", len(df))
b.metric("Stations", df.station_code.nunique())
st.line_chart(df.pivot_table(index="date", columns="station_code", values="moyenne", aggfunc="mean"), y_label="µg/m³")
st.caption("Moyenne par station et jour si plusieurs points sont présents. Valeurs issues du pipeline, sans interprétation réglementaire.")
st.dataframe(df, hide_index=True)
st.download_button("Télécharger le CSV", df.to_csv(index=False).encode("utf-8-sig"), "pollution.csv", "text/csv")
