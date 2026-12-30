"""Contrôle reproductible d'une réponse : le bon chiffre ne suffit pas sans la bonne citation."""
from eval.metrics import normalize
from rag.citations import check_citations, is_abstention


def meets_reference(answer, sources, expected):
    """expected = {"abstain": True} ou {"value": "...", "doc_id": ..., "version": ..., "page": ...}.
    Contrôle littéral d'un jeu de référence annoté, pas un juge sémantique général.
    """
    cited, invalid = check_citations(answer, len(sources))
    if invalid:
        return False
    if expected.get("abstain"):
        return not cited and is_abstention(answer)
    value = normalize(expected["value"])
    if not cited or value not in normalize(answer):
        return False
    return any(
        s.get("doc_id") == expected["doc_id"]
        and s.get("version") == expected["version"]
        and expected["page"] in s.get("pages", [])
        and value in normalize(s.get("text", ""))
        for s in (sources[i - 1] for i in cited)
    )
