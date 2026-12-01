"""API de prédiction Demoday : lancer depuis la racine avec uvicorn work.api:app."""

from contextlib import asynccontextmanager
import logging
from math import isfinite
from pathlib import Path
from typing import Annotated, Literal, get_args

import joblib
import pandas as pd
from fastapi import FastAPI, Form, HTTPException
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat


# Le chemin reste correct quel que soit le dossier depuis lequel on lance l'API.
RACINE = Path(__file__).resolve().parents[1]
DOSSIERS_MODELES = [RACINE / "models", RACINE / "data" / "ml"]
MODELES = {}
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Charger les modèles une seule fois, au démarrage du serveur."""
    MODELES.clear()
    for polluant in ("O3", "NO2"):
        # Chercher d'abord dans models/, puis dans le dossier temporaire data/ml/.
        chemin = None
        for dossier in DOSSIERS_MODELES:
            candidat = dossier / f"modele_{polluant}.joblib"
            if candidat.is_file():
                chemin = candidat
                break
        if chemin is None:
            logger.warning("Modèle %s absent de models/ et data/ml/.", polluant)
            continue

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


app = FastAPI(title="Demoday - Prédiction de pollution", lifespan=lifespan)


class FormulairePrediction(BaseModel):
    """Champs affichés par Swagger ; les catégories seront encodées en 0/1."""

    model_config = ConfigDict(extra="forbid")
    polluant: Literal["O3", "NO2"]
    temp_c: FiniteFloat = Field(description="Température moyenne (°C)")
    temp_max_c: FiniteFloat = Field(description="Température maximale (°C)")
    rh_pct: FiniteFloat = Field(ge=0, le=100, description="Humidité relative (%)")
    wind_ms: FiniteFloat = Field(ge=0, description="Vent (m/s)")
    mslp_hpa: FiniteFloat = Field(gt=0, description="Pression au niveau de la mer (hPa)")
    pblh_m: FiniteFloat = Field(ge=0, description="Hauteur de couche limite (m)")
    gust_ms: FiniteFloat = Field(ge=0, description="Rafales (m/s)")
    cloud_fraction: FiniteFloat = Field(ge=0, le=1, description="Fraction nuageuse (0 à 1)")
    precip_mm: FiniteFloat = Field(ge=0, description="Précipitations (mm)")
    solar_mj_m2: FiniteFloat = Field(ge=0, description="Rayonnement solaire (MJ/m²)")
    mois: int = Field(ge=1, le=12)
    jour_semaine: int = Field(ge=0, le=6, description="0 = lundi, 6 = dimanche ; week-end calculé")
    type_station: Literal["background", "industrial", "traffic"]
    zone: Literal["rural", "rural-nearcity", "rural-regional", "suburban", "urban"]
    code_pays: Literal["CH", "FR"]
    veille: FiniteFloat = Field(ge=0, description="Pollution de la veille (µg/m³) : moyenne NO2 ou max glissant 8 h O3")
    temp_max_c_veille: FiniteFloat = Field(description="Température maximale de la veille (°C)")
    wind_ms_veille: FiniteFloat = Field(ge=0, description="Vent de la veille (m/s)")
    pblh_m_veille: FiniteFloat = Field(ge=0, description="Hauteur de couche limite de la veille (m)")
    precip_mm_veille: FiniteFloat = Field(ge=0, description="Précipitations de la veille (mm)")
    solar_mj_m2_veille: FiniteFloat = Field(ge=0, description="Rayonnement solaire de la veille (MJ/m²)")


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


@app.get("/health")
def sante():
    """Contrôle de disponibilité utilisé par Render."""
    if not MODELES:
        raise HTTPException(status_code=503, detail="Aucun modèle chargé.")
    return {"statut": "ok", "modeles_charges": sorted(MODELES)}
