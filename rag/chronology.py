"""Priorité temporelle seulement pour les questions portant réellement sur une opération."""
import re
import unicodedata

ANNOUNCED = re.compile(r"\b(?:annonce\w*|projet|accord\w*|signature|initial\w*|intention)\b")
COMPLETED = re.compile(r"\b(?:finalis\w*|realisation definitive|realise\w*|achev\w*|acquis\b|acquise\b|acquereur final|rachete\w*|cede\w*)\b")
CURRENT = re.compile(r"\b(?:actuel\w*|aujourd.hui|maintenant|dernier\w*|finalement|en definitive)\b")
EVENT = re.compile(r"\b(?:acquisition|cession|vente|accord|operation|fusion|rachat|acheteur|acquereur|projet|acquis|finalis\w*)\b")
STOP = set("quel quelle quelles quels comment pourquoi quand combien etait sont avait dans pour avec lors apres "
           "avant depuis entre date annonce accord initial signature projet operation acquisition cession vente "
           "acquereur acheteur rachat finalisation finalisee finale finalise acquise acquis realise realisee "
           "derniere dernier actuel actuelle actuellement aujourd hui maintenant finalement communique rapport "
           "publication groupe societe marocaine maroc mine mines en definitive mentionne".split())


def normalized(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def title_stage(title):
    """Ne déduire une réalisation que d'une formulation explicite dans le titre."""
    text = normalized(title)
    if re.search(r"\b(?:finalisation|realisation definitive|cession finalisee|acquisition finalisee|operation finalisee|cession realisee|acquisition realisee)\b", text):
        return "completed"
    if re.search(r"\b(?:projet|signature d.un accord|conclusion d.un accord|accord (?:pour|de|relatif)|annonce)\b", text):
        return "announced"
    return None


def stage(hit):
    return hit.get("event_stage") or title_stage(hit.get("title"))


def intent(question):
    text = normalized(question)
    a, c = bool(ANNOUNCED.search(text)), bool(COMPLETED.search(text) or (EVENT.search(text) and CURRENT.search(text)))
    if a and c:
        return "overview"
    if a:
        return "announced"
    if c:
        return "completed"
    if EVENT.search(text):
        return "overview"
    return None


def topics(text):
    return {word for word in re.findall(r"\b[a-z][a-z0-9]{3,}\b", normalized(text))
            if word not in STOP}


def event_day(hit):
    value = hit.get("event_date") or hit.get("published_at")
    # Les valeurs de PostgreSQL sont des dates ; ISO pour les doubles de tests.
    return value.isoformat()[:10] if hasattr(value, "isoformat") else str(value or "")[:10]


def chronological_rank(question, hits, top_k):
    """Reranking conservateur : regroupe seulement des titres liés au thème de la question.
    Les scores de pertinence initiaux restent en place (pas de comparaison entre scores hétérogènes).
    """
    target = intent(question)
    if not target or not hits:
        return hits[:top_k]
    topics_asked = topics(question)
    # Un mot spécifique (ex. Oumejrane) doit apparaître dans le titre pour relier deux annonces.
    events = [(i, h, topics(h.get("title")) - topics(h.get("issuer"))) for i, h in enumerate(hits) if stage(h)]
    anchors = [(i, h, keys) for i, h, keys in events if keys & topics_asked]
    if not anchors:
        return hits[:top_k]
    _, anchor, anchor_topics = max(anchors, key=lambda item: (len(item[2] & topics_asked), -item[0]))
    shared = anchor_topics & topics_asked
    related = [(i, h) for i, h, keys in events
               if keys & shared and (not anchor.get("issuer_id") or h.get("issuer_id") == anchor["issuer_id"])]
    if not related:
        return hits[:top_k]
    years = set(re.findall(r"\b(?:19|20)\d{2}\b", question))
    # Si une année est précisée, ne pas promouvoir des publications d'une autre année.
    if years:
        related = [(i, h) for i, h in related if event_day(h)[:4] in years]
        if not related:
            return hits[:top_k]
    preferred_stage = "completed" if target == "overview" else target
    preferred = [(i, h) for i, h in related if stage(h) == preferred_stage]
    if not preferred:
        return hits[:top_k]
    # Un document avec une date connue est préféré ; plus récent en cas d'état actuel.
    chosen_i, chosen = max(preferred, key=lambda item: (event_day(item[1]), -item[0]))
    ordered = [chosen]
    used = {chosen_i}
    if top_k > 1 and not years:
        # Conserver un autre stade pertinent du même événement pour expliquer son évolution.
        counterparts = [(i, h) for i, h in related if stage(h) != preferred_stage
                        and h["doc_id"] != chosen["doc_id"]]
        if counterparts:
            other_i, other = max(counterparts, key=lambda item: (event_day(item[1]), -item[0]))
            ordered.append(other)
            used.add(other_i)
    ordered.extend(h for i, h in enumerate(hits) if i not in used)
    return ordered[:top_k]
