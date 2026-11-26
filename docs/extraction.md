# Extraction des données

Cette étape récupère les données brutes depuis leurs sources et les dépose dans le bucket S3 du projet.
Elle est assurée par trois scripts Python, dans le dossier `src/`.

## Vue d'ensemble

```mermaid
flowchart LR
    A["API EEA<br/>(qualité de l'air)"] -->|extract_eea.py| S3[("Bucket S3<br/>data/raw/")]
    B["Google Earth Engine<br/>(météo ERA5)"] -->|extract_meteo.py| S3
    C["Zenodo<br/>(métadonnées des stations)"] -->|extract_metadata.py| S3
    S3 --> L["load : nettoyage<br/>et chargement"] --> DB[("PostgreSQL<br/>(Neon)")]
```

## Sources

| Données | Source | Contenu | Format |
|---|---|---|---|
| Qualité de l'air | [Service de téléchargement de l'EEA](https://eeadmz1-downloads-webapp.azurewebsites.net/) | Mesures horaires de **NO₂** et d'**O₃**, France et Suisse, données **vérifiées** (jeu E1a) | Un fichier parquet par point de mesure (une station × un polluant), avec tout son historique |
| Météo | [ERA5](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels?tab=overview) (réanalyse de l'ECMWF), via [Google Earth Engine](https://developers.google.com/earth-engine/datasets/catalog/ECMWF_ERA5_HOURLY) | Indicateurs météo **journaliers** pour **75 villes** (France métropolitaine et Suisse), de 2013 à aujourd'hui | Un fichier CSV par mois |
| Métadonnées des stations | [Zenodo, enregistrement 17085064](https://zenodo.org/records/17085064) | Code de station, pays, type et zone de station, coordonnées | Un fichier parquet |

## Organisation du bucket S3

```
data/raw/
├── FR/          mesures EEA, France   (ex. SPO-FR01016_8.parquet)
├── CH/          mesures EEA, Suisse   (ex. SPO-CH0048A_00007_100.parquet)
├── era5/        météo, un fichier par mois (era5_2013_01.csv … )
└── metadata/    EEA_stations_meta_table.parquet
```

Le nom d'un fichier EEA contient le **code de la station** et le **code du polluant** :
`SPO-FR01016_8` → station `FR01016`, polluant `8` (NO₂). Le code `7` correspond à l'O₃.

## Prérequis

1. **Environnement Python** avec les bibliothèques `boto3`, `python-dotenv`, `requests`, `pandas`, `earthengine-api`, `sqlalchemy` et `psycopg[binary]`.
2. **Fichier `.env`** à la racine du repo : copier le modèle, puis remplir les valeurs.
   ```bash
   cp .env.example .env
   ```
   | Variable | Rôle |
   |---|---|
   | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Clé d'accès personnelle au bucket (fournie par l'administrateur du compte AWS) |
   | `AWS_DEFAULT_REGION` | Région du bucket (`eu-west-3`, Paris) |
   | `S3_BUCKET` | Nom du bucket |
   | `DATABASE_URL` | Adresse de connexion à la base Neon |
   | `GEE_PROJECT` | Identifiant du projet Google Cloud enregistré pour Earth Engine |

   Le fichier `.env` est listé dans le `.gitignore` : il ne doit **jamais** être publié.
3. **Earth Engine** (pour la météo uniquement) : un projet Google Cloud enregistré pour un usage non commercial, et une authentification faite une fois par machine, dans un notebook :
   ```python
   import ee
   ee.Authenticate(auth_mode="notebook")
   ```
   Le jeton obtenu expire au bout d'une semaine : il faut alors refaire cette étape.

## Mode d'emploi

Toutes les commandes se lancent **depuis la racine du repo**.

**1. Vérifier les accès**
```bash
python src/check_connexions.py
```
Le script teste les variables du `.env`, le bucket S3, la base Neon, l'API de l'EEA, Zenodo et Earth Engine.
Chaque test affiche `OK` ou `ÉCHEC` avec la cause. Aucun secret n'est affiché.

**2. Lancer les extractions**
```bash
python src/extract_metadata.py   # quelques secondes
python src/extract_eea.py        # quelques minutes au premier lancement (1 175 fichiers, environ 1,2 Go)
python src/extract_meteo.py      # environ 45 minutes au premier lancement (167 mois)
```
Chaque script affiche son avancement, puis un bilan (fichiers envoyés, échecs éventuels).

## Fonctionnement

- **Seuls les fichiers manquants sont téléchargés.** Chaque script regarde d'abord ce qui est déjà dans S3. Il peut donc être relancé sans risque, par exemple après une interruption : il reprend là où il s'était arrêté.
- **Rien n'est jamais supprimé dans S3**, même si une donnée disparaît de la source. Les données brutes sont conservées telles quelles.
- **Le mois météo en cours** (incomplet) est ré-extrait et remplacé à chaque lancement, pour récupérer les nouveaux jours.
- **Plusieurs tentatives** sont faites en cas d'erreur réseau (3 par fichier ou par mois). Les fichiers toujours en échec sont listés en fin de script : il suffit de relancer.
- **Les calculs météo sont faits sur les serveurs de Google**, par tranches de 7 jours : au-delà, Earth Engine refuse la requête (« Too many concurrent aggregations »).

## Données météo produites

Une ligne par ville et par jour, les jours étant des **jours UTC** (de 00:00 à 24:00 UTC).
La description des colonnes (types, unités, clé primaire) se trouve dans le
[dictionnaire des données ERA5](dictionnaire_donnees_era5.md).

ERA5 a une résolution d'environ 25 km : toutes les stations d'une même ville partagent donc la même météo.

## Limites connues

- **Mise à jour des mesures EEA** : un fichier déjà présent dans S3 n'est pas retéléchargé, même si l'EEA y a ajouté de nouvelles mesures. Pour forcer la mise à jour, mettre `FORCER = True` dans `src/extract_eea.py`.
- **Données vérifiées** : le jeu E1a est validé par les pays avec environ un an de décalage. Les mesures les plus récentes n'y figurent pas encore.
- **Métadonnées** : le fichier Zenodo couvre les stations actives entre 2015 et 2023. 18 points de mesure sur 1 175 n'y figurent pas et ne peuvent pas être localisés.
- **Météo récente** : ERA5 est publié avec quelques jours de décalage. Le dernier jour peut être incomplet : la colonne `accum_hours` vaut alors 23. Ces lignes sont à écarter au nettoyage.
- **Fuseau horaire** : la météo est en jours UTC. L'agrégation journalière des mesures de pollution doit utiliser la même définition du jour.

## Fichiers

| Fichier | Rôle |
|---|---|
| `src/s3_utils.py` | Fonctions communes : connexion à S3, vérification d'existence, liste et envoi de fichiers |
| `src/extract_eea.py` | Extraction des mesures NO₂ et O₃ |
| `src/extract_meteo.py` | Extraction de la météo ERA5 |
| `src/extract_metadata.py` | Extraction des métadonnées des stations |
| `src/check_connexions.py` | Vérification de tous les accès du projet |
