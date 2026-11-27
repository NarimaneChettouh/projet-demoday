"""Interface Streamlit du dashboard pollution."""

import streamlit as st

from functions import (
    charger_bornes,
    charger_dimensions,
    charger_mesures,
    debut_par_defaut,
    export_csv,
    lire,
    preparer_mesures,
    serie_journaliere,
    stations_disponibles,
)

st.set_page_config(page_title="Pollution · Neon", layout="wide")
st.title("Qualité de l'air")
st.caption("Données journalières du pipeline EEA · µg/m³")

try:
    if st.sidebar.button("Actualiser"):
        lire.clear()

    dimensions = charger_dimensions()
    if dimensions.empty:
        st.info("Aucune donnée disponible.")
        st.stop()

    code_pays = st.sidebar.selectbox("Pays", sorted(dimensions.code_pays.unique()))
    choix = dimensions[dimensions.code_pays == code_pays]
    polluant = st.sidebar.selectbox("Polluant", sorted(choix.polluant.unique()))
    stations = stations_disponibles(dimensions, code_pays, polluant)
    station = st.sidebar.selectbox("Station", ["Toutes", *stations])

    premiere, derniere = charger_bornes(code_pays, polluant)
    periode = st.sidebar.date_input(
        "Période",
        value=(debut_par_defaut(premiere, derniere), derniere),
        min_value=premiere,
        max_value=derniere,
    )
    if len(periode) != 2:
        st.info("Sélectionner le début et la fin.")
        st.stop()
    debut, fin = periode
    if (fin - debut).days > 365:
        st.warning("Limiter la période à 366 jours.")
        st.stop()

    df = charger_mesures(code_pays, polluant, station, debut, fin)
except Exception:
    st.error("Lecture Neon impossible. Vérifier DATABASE_URL, les droits et la table attendue.")
    st.stop()

if len(df) > 50000:
    st.warning("Plus de 50 000 lignes : réduire la période ou choisir une station.")
    st.stop()
if df.empty:
    st.info("Aucune donnée pour ces filtres.")
    st.stop()

df = preparer_mesures(df)
a, b = st.columns(2)
a.metric("Lignes", len(df))
b.metric("Stations", df.station_code.nunique())
st.line_chart(serie_journaliere(df), y_label="µg/m³")
st.caption(
    "Moyenne journalière par station. Le maximum des moyennes glissantes sur 8 h "
    "est disponible dans le tableau et le CSV lorsqu’il est renseigné. "
    "Valeurs issues du pipeline, sans interprétation réglementaire."
)
st.dataframe(df, hide_index=True)
st.download_button("Télécharger le CSV", export_csv(df), "pollution.csv", "text/csv")
