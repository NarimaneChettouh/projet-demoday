"""API Prediction pollution
La documentation est accessible sur le fichier docs/readme_api.md
"""

from contextlib import asynccontextmanager
import logging
from math import isfinite
from pathlib import Path
from typing import Annotated, Literal, get_args

import joblib
import pandas as pd
from fastapi import FastAPI, Form, HTTPException
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator


###############################################################################
# CHARGEMENT DES MODELES JOBLIB
###############################################################################

RACINE = Path(__file__).resolve().parents[1]
DOSSIER_MODELES = RACINE / "models"
MODELES = {}
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Charger les modèles une seule fois, au démarrage du serveur."""
    MODELES.clear()
    for polluant in ("O3", "NO2"):
        chemin = DOSSIER_MODELES / f"modele_{polluant}.joblib"
        # Charger uniquement les fichiers de confiance produits par le projet.
        paquet = joblib.load(chemin)
        logger.info("Modèle %s chargé depuis %s", polluant, chemin)
        if not isinstance(paquet, dict) or not {"modele", "variables"} <= paquet.keys():
            raise ValueError(f"{chemin.name} : dictionnaire modele / variables attendu.")
        variables = list(paquet["variables"])
        if (not variables or not all(isinstance(v, str) for v in variables)
                or len(set(variables)) != len(variables)
                or not callable(getattr(paquet["modele"], "predict", None))):
            raise ValueError(f"{chemin.name} : modèle ou liste de variables invalide.")
        MODELES[polluant] = {"modele": paquet["modele"], "variables": variables}
    yield
    MODELES.clear()

###############################################################################
# CREATION DE L'APPLICATION FASTAPI
###############################################################################


app = FastAPI(title="Prédiction des niveaux de pollution O3 et NO2", lifespan=lifespan)

###############################################################################
# MODULE PYDANTIC DE VERIFICATION DE VALIDITE DES DONNEES
###############################################################################

class FormulairePrediction(BaseModel):
    """Formulaire Swagger prérempli à partir des données historiques de NO2, Metz (FR01011), le 25/11/2025."""

    # Plages de travail retenues pour le projet, pas des limites physiques.
    # Les champs omis utilisent les valeurs par défaut ci-dessous.
    model_config = ConfigDict(extra="forbid", validate_default=True)
    polluant: Literal["O3", "NO2"] = "NO2"
    temp_c: FiniteFloat = Field(default=4.797998, ge=-15, le=35, description="Température moyenne (°C)")
    temp_max_c: FiniteFloat = Field(default=5.6928344, ge=-10, le=45, description="Température maximale (°C)")
    rh_pct: FiniteFloat = Field(default=93.01052, ge=0, le=100, description="Humidité relative (%)")
    wind_ms: FiniteFloat = Field(default=3.390558, ge=0, le=20, description="Vent moyen (m/s)")
    mslp_hpa: FiniteFloat = Field(default=1004.33484, ge=960, le=1060, description="Pression au niveau de la mer (hPa)")
    pblh_m: FiniteFloat = Field(default=397.4661, ge=0, le=2500, description="Hauteur de couche limite (m)")
    gust_ms: FiniteFloat = Field(default=9.140328, ge=0, le=45, description="Rafales (m/s)")
    cloud_fraction: FiniteFloat = Field(default=0.99363583, ge=0, le=1, description="Fraction nuageuse (0 à 1)")
    precip_mm: FiniteFloat = Field(default=5.7816505, ge=0, le=150, description="Précipitations (mm/jour)")
    solar_mj_m2: FiniteFloat = Field(default=1.14144, ge=0, le=35, description="Rayonnement solaire (MJ/m²/jour)")
    mois: int = Field(default=11, ge=1, le=12, description="1 = janvier, 12 = décembre")
    jour_semaine: int = Field(default=1, ge=0, le=6, description="0 = lundi, 6 = dimanche ; week-end calculé")
    type_station: Literal["background", "industrial", "traffic"] = "background"
    zone: Literal["rural", "rural-nearcity", "rural-regional", "suburban", "urban"] = "urban"
    code_pays: Literal["CH", "FR"] = "FR"
    veille: FiniteFloat = Field(default=16.558333333333334, ge=0, le=300,
        description="Pollution de la veille (µg/m³) : NO2 de 0 à 200 (moyenne), O3 de 0 à 300 (max glissant 8 h). Le défaut concerne NO2 : remplacer cette valeur pour O3.")
    temp_max_c_veille: FiniteFloat = Field(default=7.9586425, ge=-10, le=45, description="Température maximale de la veille (°C)")
    wind_ms_veille: FiniteFloat = Field(default=3.4431777, ge=0, le=20, description="Vent moyen de la veille (m/s)")
    pblh_m_veille: FiniteFloat = Field(default=319.69586, ge=0, le=2500, description="Hauteur de couche limite de la veille (m)")
    precip_mm_veille: FiniteFloat = Field(default=3.830433, ge=0, le=150, description="Précipitations de la veille (mm/jour)")
    solar_mj_m2_veille: FiniteFloat = Field(default=2.009536, ge=0, le=35, description="Rayonnement solaire de la veille (MJ/m²/jour)")

    ###############################################################################
    # CHANGEMENT DE LA PLAGE ACCEPTABLE EN FONCTION DU POLLUANT
    ###############################################################################


    @model_validator(mode="after")
    def verifier_veille(self):
        # La borne haute dépend du polluant sélectionné.
        if self.polluant == "NO2" and self.veille > 200:
            raise ValueError("Pour NO2, veille doit être comprise entre 0 et 200 µg/m³.")
        return self

###############################################################################
# ENDPOINT PREDICT DE L'API 
###############################################################################


@app.post("/predict")
def predire_formulaire(formulaire: Annotated[FormulairePrediction, Form()]):

    """Remplir les champs puis cliquer sur Execute pour obtenir une prédiction."""

    valeurs = formulaire.model_dump(exclude={"polluant", "type_station", "zone", "code_pays"})
    valeurs["week_end"] = int(formulaire.jour_semaine >= 5)
    
    # Même encodage que pd.get_dummies dans le notebook d'entraînement.
    for nom in ("type_station", "zone", "code_pays"):
        for categorie in get_args(FormulairePrediction.model_fields[nom].annotation):
            valeurs[f"{nom}_{categorie}"] = int(getattr(formulaire, nom) == categorie)
    paquet = MODELES.get(formulaire.polluant)
    if paquet is None:
        raise HTTPException(status_code=503, detail="Modèle indisponible pour ce polluant.")

    variables = paquet["variables"]
    if set(variables) != set(valeurs):
        raise HTTPException(status_code=500, detail="Le modèle ne correspond pas aux champs du formulaire.")

    # L'ordre des colonnes doit être identique à celui de l'entraînement.
    entree = pd.DataFrame([valeurs], columns=variables)
    try:
        prediction = float(paquet["modele"].predict(entree)[0])
        if not isfinite(prediction):
            raise ValueError("Prédiction non finie.")
    except Exception:
        logger.exception("Échec de prédiction pour %s", formulaire.polluant)
        raise HTTPException(status_code=500, detail="Échec du calcul de prédiction.") from None

    return {"polluant": formulaire.polluant, "prediction": prediction, "unite": "µg/m³"}

##############################################################################
# ENDPOINT SANTE DE L'API VERIFIE QUE LES MODELES SONT ACCESSIBLES 
##############################################################################

@app.get("/health")
def sante():
    """Contrôle de disponibilité utilisé par Render."""
    if not MODELES:
        raise HTTPException(status_code=503, detail="Aucun modèle chargé.")
    return {"statut": "ok", "modeles_charges": sorted(MODELES)}
