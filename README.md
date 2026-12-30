# Assistant sociétés cotées (S5)

RAG sur les publications AMMC de sept sociétés cotées. Nouveauté S5 : l'indexation est un vrai pipeline,
indépendant de l'application et de votre ordinateur.

```
Streamlit ── upload ──► Supabase Storage (PDF)
    │                   Supabase PostgreSQL (documents, versions, chunks, jobs)
    │                          ▲
    └─ déclenche ─► GitHub Actions : worker ──► Pinecone (vecteurs)
                         ▲
                     ammc.ma (synchronisation)
```

## Mise en route

1. Créer un projet Supabase (Free) et récupérer l'URL PostgreSQL « Session pooler », l'URL du projet et la clé secrète.
2. Dans GitHub : **Settings > Secrets and variables > Actions**, ajouter les secrets
   `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `PINECONE_API_KEY`, `DATASET_URL`
   et la variable `DATASET_SHA256`.
3. **Actions > 1. Initialiser le corpus > Run workflow**, environnement `dev`, puis `main`.
4. Sur Streamlit Cloud, déployer `app.py` avec les variables de `.env.example` dans les Secrets.

Le corpus `main` consomme environ 2,8 M de tokens d'embeddings sur les 5 M mensuels de Pinecone : l'indexer une seule fois.

## Le cycle de vie

`stored → queued → processing → indexed`, ou `needs_ocr` / `failed`. Une nouvelle version remplace l'ancienne
(`superseded`) en une transaction, quand tous ses vecteurs sont prêts.

```sql
set search_path to dev;
select status, count(*) from versions group by status;
select * from status_history order by id desc limit 10;
select title from documents where reserved;
```

## Règles de fonctionnement

- **Ajout** : l'indexation démarre seule. Décocher « Lancer l'indexation tout de suite » laisse le document `queued`.
  Si GitHub ne répond pas, il reste en file : « Lancer le worker » suffit.
- **Société** : à l'ajout d'un document, en choisir une ou la créer (nom, autres noms, secteur). « LABEL VIE S.A. » et
  « Label'Vie » sont reconnus comme la même. La nouvelle société apparaît dans la page Entreprises et les filtres, mais
  `issuers.monitored = false` : la synchronisation AMMC ne la suit pas.
- **Type de document** : liste standard, « Autre », ou un nouveau type, enregistré dans `documents.category`.
- **Retrait** : durable (`documents.withdrawn_at`). La synchronisation ignore le document jusqu'à « Restaurer » (Suivi > Retirés).
- **Synchronisation** : 5 nouveaux documents par exécution, les plus anciens d'abord. `sync_state.complete_until` n'avance
  que si tout a été traité ; sinon l'exécution suivante repart du même point, même après 7 jours.
- **Échec** : le worker est rouge tant qu'un document reste en échec, puis redevient vert une fois l'échec résolu.

## Mesures

- **Question** : trace Langfuse. Sous `retrieve` : `dense_search` (contient `active_passages`, la lecture PostgreSQL),
  puis en BM25 `bm25_load`, `bm25_build`, `bm25_score`.
- **Indexation** : durée de chaque étape et compteurs dans `jobs.result`, affichés dans Administration > Suivi.
- **Synchronisation** : dernière exécution dans `sync_state.last_run`, affichée dans son onglet.

```sql
select version_id, result->'seconds' as durees from jobs order by id desc limit 5;
```

## Fichiers

| Fichier | Rôle |
|---|---|
| `rag/schema.sql` | tables, historique automatique, protection des documents réservés |
| `rag/identity.py` | empreintes, identifiants de chunks, différences entre versions |
| `rag/catalogue.py` | enregistrer une société ou un fichier, créer un job, retirer, restaurer |
| `rag/worker.py` | traiter la file, reprendre après une panne, activer une version |
| `rag/retrieval.py` | chercher, en ne gardant que les versions actives |
| `rag/ammc.py`, `rag/bootstrap.py` | synchronisation AMMC, import initial |

## Tests

```bash
docker run -d -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:17
pip install -r requirements-local.txt && python -m pytest -q
```

## Améliorations du TP 5 intégrées à la séance 6

L'assistant conserve les modes RAG classique et Assistant intelligent, ses trois outils et les traces Langfuse.

- **OCR** : PyMuPDF teste la qualité du texte natif, puis Tesseract tente les pages illisibles. Les langues français et anglais sont installées par les workflows. En local, installer Tesseract et ses données linguistiques ; `OCR_LANGUAGES=fra+eng`. La langue arabe est facultative et doit être installée avant utilisation. Les pages irrécupérables restent signalées ; aucun texte ne signifie `needs_ocr`.
- **Tableaux** : les grilles détectées des PDF textuels donnent des passages autonomes (libellé, en-tête, unité explicite, valeur, page). L'extraction originale reste indexée. Les tableaux scannés ou complexes peuvent nécessiter une vérification manuelle ; aucune unité n'est inventée.
- **Chronologie** : préférence pour l'annonce ou la finalisation selon la question, en s'appuyant sur les titres et métadonnées explicites de documents du même sujet. Une date d'événement n'est pas confondue avec une date de publication. Le classement reste une heuristique ; vérifier les sources.
- **Administration > Suivi** : mesures OCR/tableaux, surveillance des jobs (état, âge, tentatives, erreur, heartbeat), dernier succès et passages consultables. Seuils facultatifs : `JOB_QUEUE_ALERT_MINUTES=15`, `JOB_RUNNING_ALERT_MINUTES=10`. La relance d'un échec ne crée pas de job actif en double. Cliquer sur « Lancer le worker » après une mise en file.
- **Tests** : `python -m pytest -q` avec PostgreSQL de test et Tesseract. Les cas synthétiques contrôlent l'OCR et les tableaux détectés, la chronologie, les échecs et la reprise, et les valeurs **et** les citations (document, version, page).

### Valider sur le corpus existant (environnement dev)

La mise à jour du code ne réindexe rien automatiquement et ne modifie pas le schéma SQL.
Pour bénéficier de la nouvelle extraction sur un document déjà indexé : Administration > Suivi > Tous >
choisir le document, cliquer « Réextraire avec OCR et tableaux », puis « Lancer le worker ».
Une version technique est créée à partir du même PDF, sans duplicata Storage ; l'ancienne version reste
consultable jusqu'à la réussite du job. Réextraire uniquement les documents utiles, pour ménager le quota Pinecone.

1. **OCR** : choisir un rapport comportant une page scannée (par ex. Akdital si présent), ou ajouter un PDF de démonstration avec une page image. Vérifier les compteurs OCR et la page citée.
2. **Tableaux** : réextraire le communiqué Maroc Telecom si présent. Poser deux questions séparées sur le résultat net ajusté et non ajusté, pour la même période ; vérifier les valeurs dans le PDF.
3. **Chronologie** : demander l'acquéreur annoncé dans l'accord initial Oumejrane, puis celui cité à la finalisation ; comparer les sources/dates.
4. **Jobs** : ajouter un document dans dev sans lancer immédiatement le worker ; consulter son état puis lancer le worker. Ne pas provoquer une panne en production ; les tests simulent les erreurs avec des clients locaux.
5. **Citations** : ouvrir GitHub Actions > Tests ; le scénario synthétique Fictivia vérifie 412 MDH v1 p. 2, conservation de v1 pendant l'attente, 438 MDH v2 p. 3, puis abstention après retrait.

Tester ensuite les trois outils de la séance 6 (comptage, dernières publications et comparaison de sociétés) et une trace Langfuse. Les valeurs réelles dépendent du corpus.
