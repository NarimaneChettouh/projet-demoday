# API Demoday — Prédiction de pollution

L’application `dashboard/api.py` prédit les niveaux de NO2 et d’O3 à partir
des données envoyées par formulaire.
La réponse contient le polluant, la prédiction et l’unité `µg/m³`.
## Modèles

Les deux fichiers suivants doivent être présents à la racine du dépôt :

```text
models/
├── modele_NO2.joblib
└── modele_O3.joblib
```

Chaque fichier contient le dictionnaire produit par `notebooks/Train.ipynb` :

```python
joblib.dump({"modele": modele_entraine, "variables": liste_colonnes}, chemin)
```

Les modèles sont chargés une seule fois au démarrage, uniquement depuis
`models/`. Un fichier absent ou invalide bloque le démarrage. Redémarrer le
service après le remplacement d’un modèle.

Utiliser uniquement les fichiers joblib de confiance du projet et conserver
les versions des bibliothèques utilisées pour l’entraînement. Les dépendances
de `dashboard/requirements_api.txt` indiquent actuellement des plages de
versions ; elles ne figent pas l’environnement d’entraînement.

## Lancement local

Depuis la racine du projet, dans l’environnement Python activé :

```powershell
python -m pip install -r dashboard/requirements_api.txt
python -m uvicorn dashboard.api:app --reload
```

Ouvrir [Swagger](http://127.0.0.1:8000/docs), dérouler **POST /predict**,
cliquer sur **Try it out**, modifier les champs puis cliquer sur **Execute**.

## Appel depuis Python

Utiliser le notebook `src/request_api_predict.ipynb`

## Routes

| Méthode | Route | Fonction |
|---|---|---|
| `POST` | `/predict` | Prédiction à partir d’un formulaire |
| `GET` | `/health` | Présence des modèles chargés en mémoire |

`/health` renvoie, lorsque les modèles sont chargés :

```json
{"statut": "ok", "modeles_charges": ["NO2", "O3"]}
```

Ce contrôle ne lance pas de prédiction et ne vérifie pas à nouveau les fichiers
sur disque. Les anciennes routes `/models` et `/predict/json` ne sont pas exposées.

## Formulaire et valeurs par défaut

Les 22 champs sont préremplis avec l’exemple NO2 du **25/11/2025**, station
**FR01011** (fond urbain, France), rattachée à **Metz** pour la météo.
Les champs `_veille` et `veille` correspondent au **24/11/2025**.
Les dates météo sont celles de la colonne `date_utc`.

Un champ omis utilise sa valeur par défaut ; ces valeurs sont également
validées par Pydantic. Les champs supplémentaires sont refusés. Les valeurs
numériques doivent être finies : ni NaN ni infini.

Les bornes ci-dessous sont **inclusives et appliquées par l’API**. Les plages
météo et pollution retenues pour le projet s’appuient sur les observations
Neon de 2013–2024 avec une marge arrondie. Ce sont des limites de saisie du
projet, pas des limites physiques ni une garantie de qualité de prédiction.
Les statistiques sources ne reproduisent pas exactement la matrice d’entraînement.

| Champ | Valeurs acceptées | Défaut |
|---|---|---|
| `polluant` | `O3`, `NO2` | `NO2` |
| `temp_c` | -15 à 35 | `4.797998` |
| `temp_max_c` | -10 à 45 | `5.6928344` |
| `rh_pct` | 0 à 100 | `93.01052` |
| `wind_ms` | 0 à 20 | `3.390558` |
| `mslp_hpa` | 960 à 1060 | `1004.33484` |
| `pblh_m` | 0 à 2500 | `397.4661` |
| `gust_ms` | 0 à 45 | `9.140328` |
| `cloud_fraction` | 0 à 1 | `0.99363583` |
| `precip_mm` | 0 à 150 | `5.7816505` |
| `solar_mj_m2` | 0 à 35 | `1.14144` |
| `mois` | 1 à 12 (entier) | `11` |
| `jour_semaine` | 0 à 6 (entier) | `1` |
| `type_station` | `background`, `industrial`, `traffic` | `background` |
| `zone` | `rural`, `rural-nearcity`, `rural-regional`, `suburban`, `urban` | `urban` |
| `code_pays` | `CH`, `FR` | `FR` |
| `veille` | NO2 : 0 à 200 ; O3 : 0 à 300 µg/m³ | `16.558333333333334` |
| `temp_max_c_veille` | -10 à 45 | `7.9586425` |
| `wind_ms_veille` | 0 à 20 | `3.4431777` |
| `pblh_m_veille` | 0 à 2500 | `319.69586` |
| `precip_mm_veille` | 0 à 150 | `3.830433` |
| `solar_mj_m2_veille` | 0 à 35 | `2.009536` |

Les unités sont : températures en °C, humidité en %, vent et rafales en m/s,
pression au niveau de la mer en hPa, hauteur de couche limite en m,
précipitations en mm/jour et rayonnement solaire en MJ/m²/jour.
`cloud_fraction` est une fraction de 0 à 1.

- `jour_semaine` : 0 = lundi, 1 = mardi, …, 6 = dimanche.
- `veille` : moyenne journalière NO2 ou maximum de moyenne glissante sur 8 h O3,
  en µg/m³, de la même station au jour précédent.
- Pour passer à O3, remplacer aussi la valeur par défaut de `veille`, qui
  correspond à NO2. Changer seulement `polluant` ne recalcule aucune donnée.

La borne générale de `veille` affichée dans le schéma Swagger est 300 ; un
validateur Pydantic applique en plus la borne 200 pour NO2.

L’API calcule `week_end` à partir de `jour_semaine`, encode les catégories en
colonnes 0/1 puis ordonne les colonnes comme à l’entraînement. Le client ne
doit pas envoyer ces colonnes calculées.

Le client doit conserver la cohérence du scénario : température maximale ≥
température moyenne, rafale ≥ vent moyen, et données du même lieu et des bons
jours. Ces relations entre champs ne sont pas actuellement vérifiées par l’API.



## Erreurs

| Code HTTP | Signification |
|---|---|
| `422` | Champ invalide, hors plage, supplémentaire ou borne NO2 de `veille` dépassée |
| `503` | Modèle indisponible ; pour `/health`, aucun modèle chargé |
| `500` | Variables incompatibles avec le modèle ou échec du calcul |

Les détails d’un échec de calcul sont enregistrés dans les logs du serveur.

## Déploiement Render

Créer un **Web Service Python** sur le dépôt `SebV-code/projet-demoday`.
Les fichiers de `dashboard/` et les deux fichiers joblib de `models/` doivent
être commités et poussés sur la branche déployée.

| Paramètre | Valeur |
|---|---|
| Branch | `dev` |
| Root Directory | Laisser vide : racine du dépôt |
| Build Command | `pip install -r dashboard/requirements_api.txt` |
| Start Command | `uvicorn dashboard.api:app --host 0.0.0.0 --port $PORT` |
| Health Check Path | `/health` |

Ne pas sélectionner `dashboard` comme Root Directory avec ces commandes :
le serveur doit aussi accéder au dossier `models/` situé à la racine.
Configurer `PYTHON_VERSION` avec une version complète compatible avec
l’environnement des modèles pour éviter de dépendre de la version par défaut.

Après déploiement, ouvrir `/health` puis `/docs` sur l’URL du service.
Un service en veille peut mettre du temps à répondre au premier appel.

Référence : [Déployer FastAPI sur Render](https://render.com/docs/deploy-fastapi).
