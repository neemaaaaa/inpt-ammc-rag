
"""Les outils de l'assistant : des fonctions Python ordinaires,
et leur description pour le modèle."""

from datetime import date, datetime
from rag.catalogue import name_key
from rag.generation import describe
from rag.retrieval import build_filters, matches


SCOPE = (
    "Publications du corpus consultable (au moins un document actif), "
    "hors récapitulatifs de l'AMMC. "
    "Les états financiers n'ont pas de date de publication : "
    "un filtre de dates les exclut."
)


PUBLICATIONS = """
select p.id, p.title, p.category, p.url,
       p.published_at, p.reporting_year,
       array_agg(distinct d.id) as document_ids
from publications p
join (
    select publication_id, document_id
    from publication_documents
    union
    select publication_id, id
    from documents
) link on link.publication_id = p.id
join documents d on d.id = link.document_id
where d.current_version_id is not null
  and not d.reserved
  and d.withdrawn_at is null
  and not p.is_digest
  and (
      %(issuers)s::int[] is null
      or exists (
          select 1
          from publication_issuers pi
          where pi.publication_id = p.id
          and pi.issuer_id = any(%(issuers)s)
      )
  )
  and (
      %(categories)s::text[] is null
      or p.category = any(%(categories)s)
  )
  and (
      %(date_from)s::date is null
      or p.published_at >= %(date_from)s
  )
  and (
      %(date_to)s::date is null
      or p.published_at <= %(date_to)s
  )
  and (
      %(years)s::int[] is null
      or p.reporting_year = any(%(years)s)
  )
group by p.id
"""


# =====================================================
# RECHERCHER UNE SOCIETE
# =====================================================

def find_company(db, name):

    rows = db.rows(
        "select id, name, aliases from issuers order by name"
    )

    key = name_key(name)

    exact = [
        r for r in rows
        if key in [
            name_key(n)
            for n in (r["name"], *r["aliases"])
        ]
    ]

    found = exact or [
        r for r in rows
        if key and name_key(r["name"]).startswith(key)
    ]

    if len(found) != 1:

        raise ValueError(
            f"Société inconnue ou ambiguë : {name}. "
            f"Disponibles : "
            f"{', '.join(r['name'] for r in rows)}"
        )

    return found[0]["id"]


# =====================================================
# COMBINER LES FILTRES
# =====================================================

def combine_filters(
    ctx,
    companies=None,
    date_from=None,
    date_to=None,
    reporting_year=None
):

    asked = {
        "issuers": [
            find_company(ctx.db, name)
            for name in companies or []
        ],
        "categories": [],
        "years": [
            int(reporting_year)
        ] if reporting_year else []
    }

    filters = {}

    for field, values in asked.items():

        allowed = ctx.filters.get(field)

        if allowed and not set(values) <= set(allowed):

            raise ValueError(
                "Demande hors des filtres choisis "
                "par l'utilisateur dans la page."
            )

        filters[field] = values or allowed or None

    starts = [
        ctx.filters.get("date_from"),
        date.fromisoformat(date_from)
        if date_from else None
    ]

    ends = [
        ctx.filters.get("date_to"),
        date.fromisoformat(date_to)
        if date_to else None
    ]

    filters["date_from"] = max(
        (d for d in starts if d),
        default=None
    )

    filters["date_to"] = min(
        (d for d in ends if d),
        default=None
    )

    if (
        filters["date_from"]
        and filters["date_to"]
        and filters["date_from"] > filters["date_to"]
    ):

        raise ValueError(
            "Période vide, ou hors des filtres "
            "choisis par l'utilisateur dans la page."
        )

    return filters


# =====================================================
# AJOUTER UNE SOURCE SQL
# =====================================================

def add_catalogue_source(
    ctx,
    filters,
    total,
    publications=()
):

    names = ctx.db.rows(
        "select name from issuers "
        "where id = any(%s) order by name",
        (filters["issuers"] or [],)
    )

    used = {
        "sociétés": [r["name"] for r in names],
        "types": filters["categories"],
        "exercices": filters["years"],
        "du": filters["date_from"],
        "au": filters["date_to"]
    }

    used = {
        label: value
        for label, value in used.items()
        if value
    }

    ctx.sources.append({
        "kind": "catalogue",
        "total": total,
        "filters": used,
        "publications": publications,
        "at": datetime.now()
    })

    return {
        "source": len(ctx.sources),
        "total": total,
        "filters": used,
        "scope": SCOPE
    }


# =====================================================
# OUTIL 1 : COMPTER LES PUBLICATIONS
# =====================================================

def count_publications(
    ctx,
    companies=None,
    date_from=None,
    date_to=None,
    reporting_year=None
):

    filters = combine_filters(
        ctx,
        companies,
        date_from,
        date_to,
        reporting_year
    )

    rows = ctx.db.rows(
        f"""
        select category, count(*) as n
        from ({PUBLICATIONS}) found
        group by category
        order by n desc
        """,
        filters
    )

    result = add_catalogue_source(
        ctx,
        filters,
        sum(r["n"] for r in rows)
    )

    return {
        **result,
        "by_category": {
            r["category"]: r["n"]
            for r in rows
        }
    }


# =====================================================
# OUTIL 2 : LISTER LES PUBLICATIONS
# TODO 1, 2, 3 et 4 COMPLETES
# =====================================================

def list_publications(
    ctx,
    companies=None,
    date_from=None,
    date_to=None,
    reporting_year=None,
    limit=5
):

    filters = combine_filters(
        ctx,
        companies,
        date_from,
        date_to,
        reporting_year
    )

    limit = min(max(int(limit or 5), 1), 10)

    # TODO 1 : Trier et limiter les publications

    sql = f"""
        select *, count(*) over () as total
        from ({PUBLICATIONS}) found
        order by published_at desc nulls last,
                 id desc
        limit %(limit)s
    """

    fields = (
        "title",
        "category",
        "published_at",
        "reporting_year",
        "document_ids"
    )

    # TODO 2 : Executer la requete SQL

    rows = ctx.db.rows(
        sql,
        {**filters, "limit": limit}
    )

    # TODO 3 : Recuperer le total et creer la source

    total = rows[0]["total"] if rows else 0

    result = add_catalogue_source(
        ctx,
        filters,
        total,
        rows
    )

    # TODO 4 : Construire le resultat final

    return {
        **result,
        "truncated": total > len(rows),
        "publications": [
            {
                field: row[field]
                for field in fields
            }
            for row in rows
        ]
    }


# =====================================================
# OUTIL 3 : RECHERCHER DES PASSAGES
# =====================================================

def search_passages(
    ctx,
    query,
    company=None,
    document_ids=None,
    top_k=4
):

    chosen = combine_filters(
        ctx,
        [company] if company else None
    )

    filters = build_filters(
        chosen["issuers"],
        chosen["categories"],
        chosen["date_from"],
        chosen["date_to"],
        chosen["years"]
    )

    if document_ids:

        filters["document_id"] = {
            "$in": list(document_ids)
        }

    if company and company.lower() not in query.lower():

        query = f"{company} {query}"

    hits = ctx.retriever.retrieve(
        query,
        min(max(int(top_k or 4), 1), 6),
        ctx.mode,
        filters,
        rerank=ctx.rerank
    )

    passages = []

    for hit in hits:

        if not matches(hit, filters):
            continue

        known = [
            s.get("chunk_id")
            for s in ctx.sources
        ]

        if hit["chunk_id"] not in known:

            ctx.sources.append({
                "kind": "passage",
                **hit
            })

            known.append(hit["chunk_id"])

        passages.append({
            "source": known.index(hit["chunk_id"]) + 1,
            "about": describe(hit),
            "document_id": hit["doc_id"],
            "text": hit["text"]
        })

    return {
        "passages": passages
    }


# =====================================================
# FONCTIONS AUTORISEES
# TODO 6 COMPLETE
# =====================================================

FUNCTIONS = {
    "search_passages": search_passages,
    "count_publications": count_publications,
    "list_publications": list_publications
}


# =====================================================
# DESCRIPTION DES OUTILS POUR LE MODELE
# =====================================================

def tool(name, description, required=(), **parameters):

    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": parameters,
                "required": list(required)
            }
        }
    }


CATALOGUE_FILTERS = {

    "companies": {
        "type": "array",
        "items": {
            "type": "string"
        },
        "description": "Noms des sociétés"
    },

    "date_from": {
        "type": "string",
        "description": "Publié à partir du, AAAA-MM-JJ"
    },

    "date_to": {
        "type": "string",
        "description": "Publié jusqu'au, AAAA-MM-JJ"
    },

    "reporting_year": {
        "type": "integer",
        "description": (
            "Exercice des états financiers uniquement. "
            "Pour « publié en 2026 », utiliser les dates."
        )
    }
}


TOOLS = [

    # Outil 1 : compter

    tool(
        "count_publications",
        "Compte les publications du corpus, au total "
        "et par type. Ne donne ni montant, ni effectif, "
        "ni aucun chiffre écrit dans un document : "
        "pour cela, search_passages.",
        **CATALOGUE_FILTERS
    ),

    # Outil 2 : lister
    # TODO 5 COMPLETE

    tool(
        "list_publications",
        "Liste les publications de la plus récente "
        "à la plus ancienne. Utiliser cet outil pour "
        "retrouver les dernières publications, "
        "leurs titres et leurs dates.",
        **CATALOGUE_FILTERS,
        limit={
            "type": "integer",
            "description": (
                "Nombre de publications à retourner, "
                "de 1 à 10, 5 par défaut."
            )
        }
    ),

    # Outil 3 : rechercher

    tool(
        "search_passages",
        "Cherche des extraits de PDF. "
        "Pour un chiffre, un fait, une explication. "
        "Pour comparer deux sociétés, faire deux recherches.",

        required=["query"],

        query={
            "type": "string",
            "description": (
                "Ce qu'on cherche, avec la société et la période"
            )
        },

        company={
            "type": "string",
            "description": "Nom d'une seule société"
        },

        document_ids={
            "type": "array",
            "items": {
                "type": "string"
            },
            "description": (
                "Chercher dans ces documents seulement"
            )
        },

        top_k={
            "type": "integer",
            "description": "1 à 6, 4 par défaut"
        }
    )
]
