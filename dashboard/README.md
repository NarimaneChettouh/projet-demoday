# Dashboard Streamlit — qualité de l’air

`app.py` lit les mesures journalières stockées dans Neon (PostgreSQL) et les affiche dans une interface Streamlit. L’application ne crée pas les tables et n’alimente pas la base : les données doivent déjà avoir été chargées par le pipeline.

## Lancer en local

### 1. Préparer Python

Depuis un terminal PowerShell ouvert **à la racine du projet** (le dossier qui contient `requirements.txt` et `dashboard/`) :

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Ces commandes créent un environnement isolé et installent les dépendances du projet. Elles ne nécessitent pas d’activer l’environnement dans PowerShell. Si un environnement Python existe déjà, il est possible de l’utiliser à la place.

### 2. Configurer la connexion Neon

Créer ou compléter le fichier `.env` **à la racine du projet**, avec la chaîne de connexion fournie par Neon :

```dotenv
DATABASE_URL=postgresql://UTILISATEUR:MOT_DE_PASSE@HOTE/BASE?sslmode=require
```

Remplacer cet exemple par la chaîne réelle, sans la publier. Le fichier `.env` est ignoré par Git. Les identifiants AWS et Earth Engine ne sont pas nécessaires pour utiliser le dashboard.

`app.py` recherche le `.env` par rapport à son propre emplacement : `dashboard/app.py` → `.env` dans le dossier parent. Une variable `DATABASE_URL` déjà définie dans l’environnement du processus est prioritaire sur le fichier.

La machine doit avoir accès à Internet pour interroger Neon : l’interface tourne en local, mais la base reste distante.

### 3. Démarrer Streamlit

Toujours depuis la racine du projet :

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

Ouvrir l’adresse indiquée dans le terminal, généralement [http://localhost:8501](http://localhost:8501). Garder le terminal ouvert pendant l’utilisation. Pour arrêter le serveur, appuyer sur `Ctrl+C`.

Si le port est occupé :

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py --server.port=8502
```

## Données attendues

L’application interroge la table `public.mesures_journalieres`, utilisée par `filtre_pollution.py`, avec les colonnes suivantes :

| Colonne | Utilisation |
|---|---|
| `pays` | Filtre du pays |
| `polluant` | Filtre du polluant |
| `station_code` | Filtre et courbes par station |
| `date` | Sélection de la période et axe temporel |
| `samplingpoint` | Identification du point de mesure dans le tableau |
| `moyenne` | Concentration affichée en µg/m³ |
| `nb_heures` | Nombre d’heures conservées par le pipeline, affiché dans le tableau |
| `dataset` | Jeu de données d’origine, affiché dans le tableau |

Le rôle PostgreSQL utilisé doit pouvoir lire cette table. Le dashboard n’utilise pas les tables météo, les prédictions ou la vue proposée dans `work/schema.sql`.

## Fonctionnement de `app.py`

### Connexion et cache

La fonction `moteur()` crée un moteur SQLAlchemy avec le pilote psycopg 3. Elle impose SSL (`sslmode=require`), un délai de connexion de 15 secondes, des transactions en lecture seule et une limite de 30 secondes par instruction SQL.

Le moteur est conservé par `st.cache_resource` pour être réutilisé lors des réexécutions Streamlit. Le pool est configuré avec deux connexions et autorise une connexion supplémentaire ; `pool_pre_ping` vérifie les connexions avant réutilisation.

La fonction `lire()` exécute une requête SQL et retourne un DataFrame pandas. Ses résultats sont conservés par `st.cache_data` pendant 300 secondes, avec au plus 32 entrées de cache. Les valeurs des filtres sont transmises comme paramètres SQL.

### Filtres et chargement

À chaque interaction, Streamlit réexécute le script en réutilisant les caches disponibles.

1. Une première requête récupère les combinaisons pays, polluant et station présentes dans la table.
2. Les listes de sélection sont adaptées au pays puis au polluant choisis.
3. Une requête détermine les dates minimale et maximale pour ce pays et ce polluant. Ces bornes ne sont pas recalculées pour la station sélectionnée.
4. Par défaut, la période couvre les 31 derniers jours calendaires jusqu’à la dernière date disponible, dans la limite de l’historique présent.
5. La requête des mesures applique le pays, le polluant, les dates incluses et, si elle est choisie, la station.

La période est limitée à 366 jours inclus. La requête lit au maximum 50 001 lignes afin de détecter le dépassement de 50 000 lignes : dans ce cas, l’application demande de réduire la sélection et n’affiche pas de résultat partiel.

### Affichage et export

- Deux indicateurs affichent le nombre de lignes sélectionnées et le nombre de stations distinctes.
- Le graphique présente une courbe par station. Si plusieurs lignes existent pour une station et une date, leurs valeurs `moyenne` sont moyennées pour le graphique.
- Le tableau conserve les lignes de la sélection, sans cette agrégation graphique.
- Le bouton de téléchargement exporte ces mêmes lignes dans `pollution.csv`, en UTF-8 avec BOM. Le pays et le polluant ne sont pas inclus dans le CSV actuel : ils restent les filtres visibles dans l’interface.

Le dashboard affiche les concentrations calculées par le pipeline sans appliquer de seuil sanitaire ni d’interprétation réglementaire. En particulier, l’affichage ne recalcule pas un indicateur O3 sur huit heures.

Le bouton **Actualiser** vide le cache des requêtes de `lire()` et recharge les données ; il ne lance pas le pipeline d’alimentation. L’expiration du cache permet une nouvelle lecture à la prochaine réexécution, sans rafraîchissement automatique de la page au bout de cinq minutes.

## Vérifications et dépannage

| Situation | Vérification |
|---|---|
| `python` introuvable | Utiliser une installation Python accessible dans le terminal, puis recréer l’environnement. |
| `ModuleNotFoundError` | Installer `requirements.txt` avec le même interpréteur que celui utilisé pour lancer Streamlit. |
| « Lecture Neon impossible » | Vérifier `DATABASE_URL`, l’accès réseau, les droits de lecture et les colonnes de `public.mesures_journalieres`. Le message est volontairement générique : l’application ne montre pas le détail de l’exception. |
| « Aucune donnée disponible » | La table existe mais ne contient aucune combinaison pays/polluant/station. |
| « Aucune donnée pour ces filtres » | Changer la période ou la station ; la période est bornée au niveau pays/polluant. |
| Plus de 50 000 lignes | Choisir une station ou réduire la période. |
| Données anciennes | Cliquer sur **Actualiser** et vérifier que le pipeline a bien alimenté Neon. |

Après lancement, vérifier une sélection avec données, une sélection vide, le changement de station et le téléchargement CSV. Le prototype ne comporte pas d’authentification applicative ; en tenir compte avant de l’exposer au-delà de l’usage local.
