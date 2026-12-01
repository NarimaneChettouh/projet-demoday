# API Demoday

## Modèles

Placer `modele_O3.joblib` et `modele_NO2.joblib` dans `models/` à la racine.
Pour les essais actuels, l'API utilise aussi les fichiers dans `data/ml/` :
pour chaque polluant, `models/` est prioritaire, puis `data/ml/` sert de repli.
Format déjà utilisé dans `notebooks/Train.ipynb` :

```python
joblib.dump({"modele": modele_entraine, "variables": liste_colonnes}, chemin)
```

Utiliser les mêmes versions de Python, scikit-learn et XGBoost que pour
l'entraînement. Les plages de versions de requirements_api.txt sont un point
de départ : les fixer aux versions d'entraînement avant le déploiement final.
N'utiliser que des fichiers joblib de confiance : leur chargement exécute du code.
Un modèle absent est ignoré ; un fichier présent mais invalide bloque le démarrage.
Redémarrer le service après l'ajout ou le remplacement d'un modèle.

## Lancement local

Depuis la racine du projet, dans l'environnement Python activé :

```powershell
python -m pip install -r work/requirements_api.txt
python -m uvicorn work.api:app --reload
```

Documentation interactive : http://127.0.0.1:8000/docs

- `GET /health` : modèles chargés ; HTTP 503 si aucun n'est disponible.
- `POST /predict` : formulaire Swagger avec un champ par donnée à saisir.
  Les listes de choix station, zone et pays sont encodées automatiquement en
  colonnes 0/1 ; le week-end est calculé à partir du jour de semaine.

Dans `/docs`, ouvrir `POST /predict`, cliquer sur **Try it out**, remplir
les champs puis cliquer sur **Execute**. L'API utilise les données saisies ;
elle ne lit pas Neon. Les champs obligatoires, leurs unités et leurs limites
sont indiqués dans le formulaire.

## Render

Créer un Web Service Python avec la racine du dépôt comme Root Directory
(laisser le champ vide).

- Build Command : `pip install -r work/requirements_api.txt`
- Start Command : `uvicorn work.api:app --host 0.0.0.0 --port $PORT`
- Health Check Path : `/health`

**Attention : `work/` est actuellement ignoré par Git.** Pour déployer cette
version, copier les modèles retenus de `data/ml/` vers `models/` (le dossier
`data/` est également ignoré), puis ajouter explicitement les trois fichiers :

```powershell
git add -f work/api.py work/requirements_api.txt work/README_API.md
git add models/modele_O3.joblib models/modele_NO2.joblib
```

Puis les committer et les pousser sur la branche utilisée par Render.
Au moins un modèle doit être présent pour que le contrôle de santé réussisse.

Référence : https://render.com/docs/deploy-fastapi
