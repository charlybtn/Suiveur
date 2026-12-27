# Suiveur — copier les traders eToro

Outil indicatif pour suivre les traders les mieux classés sur eToro et lancer leur copie automatique via l'API publique eToro.

- Le classement, les filtres (risque, nombre de copieurs, mois positifs) et le budget sont gérés par ce programme.
- Les achats et ventes sont exécutés par eToro : quand un trader copié achète ou vend, eToro reproduit l'opération dans ta copie.
- Le mode **Démo** (compte virtuel) est le mode par défaut. Le mode **Réel** demande une confirmation supplémentaire.

> Aucun rendement n'est garanti. Le classement regarde le passé. Un trader en tête peut perdre ensuite. Copier un trader peut faire perdre de l'argent. N'investis que de l'argent que tu peux perdre.

## Limites à connaître

- Il n'existe pas de donnée publique en temps réel sur les achats et ventes des particuliers sur les actions européennes. Le suivi de traders n'est possible que sur une plateforme qui publie son classement, ici eToro.
- Un compte eToro vérifié est obligatoire pour créer des clés API (Réglages → Trading → Gestion des clés API, version web uniquement).
- eToro n'a pas de PEA.
- Les montants sont dans la devise du compte eToro (souvent USD).
- La copie est asynchrone : après l'envoi, eToro crée la copie et ajuste les positions. Le statut final se lit dans « Mes copies ».
- La sélection automatique ne porte que sur les **investisseurs populaires** (filtre `popularInvestor` d'eToro) : sans ce filtre, le tri par gain renvoie des comptes sans aucun copieur.
- Tous les profils plafonnent le **risque à 3 sur 10** (`riskScoreMax=3`).
- Un trader n'est retenu que si son **historique annuel** (lu sur eToro) est régulier : au moins 3 années complètes, au plus 1 année négative, et aucune année sous −5 %. L'année en cours est ignorée. Les candidats écartés apparaissent dans `skipped` avec le motif.
- eToro demande **au moins 200 par trader copié** (montant dans la devise du compte). Avec un budget de 250, un seul trader est copié. Pour en copier 5, prévois 1 000.
- Avant de copier, le programme demande à eToro si la copie est autorisée (éligibilité). Si eToro refuse, la copie n'est pas envoyée et le motif s'affiche.
- L'API de copie attend l'identifiant **realCID** de l'investisseur. Le `cid` du classement et le pseudo ne marchent pas (refus eToro code 972). Le programme lit donc la fiche de chaque trader (`/api/v1/user-info/people`) avant d'envoyer la copie.
- Le budget engagé est lu sur le portefeuille eToro : une copie faite à la main dans l'application compte aussi dans le budget.

## Démarrage

### 1. Obtenir les clés API

1. Crée un compte sur eToro et termine la vérification.
2. Sur la version web : **Réglages → Trading → Gestion des clés API → Créer une nouvelle clé**.
3. Note la clé API (`x-api-key`) et la clé utilisateur (`x-user-key`).

### 2. Lancer l'interface locale

```bash
python server.py
```

Ouvre http://localhost:3001. Colle les deux clés dans le formulaire. Elles restent dans le navigateur (stockage local) et ne sont jamais écrites sur le serveur.

L'interface permet de :

- voir le classement des traders par période, avec les profils **Prudent**, **Équilibré** et **Dynamique** ;
- définir un budget total et allouer un montant à chaque trader ;
- lancer la copie (vérification d'éligibilité puis demande à eToro) ;
- lister les copies en cours et les fermer ;
- suivre l'exposition ouverte et le journal des actions.

Le bouton « Voir un exemple (fictif) » affiche l'interface avec des données d'exemple clairement fictives, sans aucune exécution.

### 3. Ligne de commande

Les clés passent par des variables d'environnement :

```bash
export ETORO_API_KEY="..."
export ETORO_USER_KEY="..."
export ETORO_ENV="demo"   # demo par défaut
```

Commandes :

```bash
python -m copytrader.cli rankings --preset equilibre
python -m copytrader.cli rankings --sort -gain --limit 10 --risk-max 6 --copiers-min 100
python -m copytrader.cli copy --username "<nom_du_trader>" --amount 50
python -m copytrader.cli list
python -m copytrader.cli close --mirror 123456
python -m copytrader.cli auto --preset equilibre --budget 250 --close-dropped
```

`auto` fait le cycle complet : lit le classement, applique le profil, ferme les copies des traders sortis (option `--close-dropped`), puis lance les copies manquantes avec le budget restant réparti à parts égales. Les montants engagés sont suivis dans `state.json`.

Pour autoriser le mode réel en ligne de commande, ajoute `ETORO_ALLOW_REAL=1`. Sans cette variable, le mode réel est refusé.

## Automatisation

`.github/workflows/copytrader.yml` lance `auto` du lundi au vendredi à 08:00 UTC, ou à la demande manuelle.

1. Le dépôt est ici : https://github.com/charlybtn/Suiveur (branche `main`).
2. Dans **Settings → Secrets and variables → Actions**, ajoute `ETORO_API_KEY` et `ETORO_USER_KEY`.
3. Le workflow tourne en mode démo (`ETORO_ENV: demo`). Passe à `real` seulement quand tu es prêt, en connaissance des risques.
4. L'état des copies est conservé par le cache Actions (`state.json`).

## Structure

- `copytrader/client.py` : client de l'API eToro (classement, copie, statut, fermeture, portefeuille).
- `copytrader/selection.py` : filtres, profils, tri, répartition du budget, validation des montants.
- `copytrader/cli.py` : ligne de commande et suivi automatique.
- `server.py` : serveur local, relais vers l'API eToro et fichiers statiques.
- `static/` : interface web (HTML, CSS, JS sans dépendance).
- `tests/` : tests unitaires des règles et du client.

## Tests

```bash
python -m unittest discover -s tests -q
```

## Sécurité

- Les clés API ne sont jamais stockées côté serveur ni écrites dans les journaux.
- Dans le navigateur, elles restent dans le stockage local de l'appareil. Utilise une clé dédiée et supprime-la dans eToro si l'appareil est partagé.
- La clé eToro donne accès au compte : ne la mets jamais dans un fichier, un message ou une capture d'écran.
