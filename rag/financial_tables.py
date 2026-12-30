"""Extraction prudente de tableaux financiers textuels. Les valeurs ne sont jamais recalculées."""
import re

NUMERIC = re.compile(r"^\s*[+−-]?\s*\(?\s*\d[\d\s.,'’]*\s*\)?\s*%?\s*$")
PERIOD = re.compile(r"\b(?:19|20)\d{2}\b|\b(?:S[12]|T[1-4]|N-1|N|semestre|trimestre|exercice|période|period)\b", re.I)
UNIT = re.compile(r"\b(?:MDH|MMAD|KMAD|KDH|MAD|DH|MMDH|millions?\s+(?:de\s+)?(?:MAD|dirhams?)|milliards?\s+(?:de\s+)?(?:MAD|dirhams?))\b", re.I)


def compact(value):
    return " ".join(str(value or "").split())


def explicit_unit(text):
    """Une unité n'est conservée que si elle est explicitement lisible et non ambiguë."""
    units = {x.group(0).upper() for x in UNIT.finditer(text)}
    return next(iter(units)) if len(units) == 1 else None


def structured_rows(headers, rows, context=""):
    """Une ligne = libellé + en-tête de colonne + unité connue + valeur.
    Ignore cellules fusionnées/ambiguës, libellés vides et colonnes non numériques.
    Le texte intégral de la page reste indexé séparément.
    """
    headings = [compact(x) for x in headers]
    heading_counts = {x: headings.count(x) for x in headings}
    unit = explicit_unit(context)
    for cells in rows:
        if len(cells) != len(headings) or not cells:
            continue
        cells = [compact(x) for x in cells]
        label = cells[0]
        if not label or NUMERIC.fullmatch(label):
            continue
        for title, value in zip(headings[1:], cells[1:]):
            if not title or heading_counts[title] != 1 or not value or not NUMERIC.fullmatch(value):
                continue
            # Les variations en % sont souvent une colonne sans année. Ne pas inventer sa période.
            if not PERIOD.search(title) and not re.search(r"variation|écart|change|%", title, re.I):
                continue
            known_unit = "%" if value.endswith("%") or "%" in title else (
                explicit_unit(label + " " + title) or unit)
            yield " | ".join([label, title, "Unité : " + (known_unit or "non précisée"), "Valeur : " + value])


def extract_table_rows(page):
    """PyMuPDF détecte les grilles des PDF natifs. Une détection douteuse est ignorée."""
    records = []
    try:
        for table in page.find_tables().tables:
            header = table.header
            rows = table.extract()
            if not header or not header.names or not rows:
                continue
            # Utiliser uniquement l'unité de la zone immédiatement au-dessus du tableau.
            import pymupdf
            bounds = pymupdf.Rect(table.bbox)
            above = pymupdf.Rect(bounds.x0, max(0, bounds.y0 - 55), bounds.x1, bounds.y0)
            nearby = page.get_text(clip=above, sort=True)
            body = rows if header.external else rows[1:]
            records.extend(structured_rows(header.names, body, nearby))
    except (RuntimeError, ValueError, TypeError, AttributeError, IndexError):
        # Le texte natif reste disponible si le détecteur ne sait pas interpréter une mise en page.
        pass
    return list(dict.fromkeys(records))


def adjustment_intent(question):
    """Différencie explicitement ajusté et non ajusté (y compris les pluriels)."""
    from rag.chronology import normalized
    q = normalized(question)
    non = bool(re.search(r"\bnon[-\s]+ajuste\w*\b", q))
    adjusted = bool(re.search(r"\bajuste\w*\b", re.sub(r"\bnon[-\s]+ajuste\w*\b", "", q)))
    return None if adjusted == non else ("non" if non else "yes")


def prioritize_rows(question, hits, top_k):
    """Favorise une ligne de tableau qui correspond au libellé demandé ET à son exercice.
    Si les éléments sont ambigus, ne modifie pas le classement.
    """
    from rag.chronology import normalized
    target = adjustment_intent(question)
    if not target:
        return hits[:top_k]
    q = normalized(question)
    years = set(re.findall(r"\b(?:19|20)\d{2}\b", q))
    indicators = set(re.findall(r"\b(?:ebitda|resultat|benefice|net|marge|chiffre|affaires|revenu|profit)\b", q))
    if not indicators:
        return hits[:top_k]
    selected = []
    for rank, hit in enumerate(hits):
        text = hit["text"]
        if " | Unité : " not in text or " | Valeur : " not in text:
            continue
        label, heading, *_ = text.split(" | ")
        if adjustment_intent(label) != target:
            continue
        matches = {w for w in indicators if re.search(r"\b" + w + r"\b", normalized(label))}
        if matches != indicators:
            continue
        if years and not years.intersection(re.findall(r"\b(?:19|20)\d{2}\b", heading)):
            continue
        selected.append((rank, hit))
    if not selected:
        return hits[:top_k]
    promoted = {i for i, _ in selected}
    return ([h for _, h in selected] + [h for i, h in enumerate(hits) if i not in promoted])[:top_k]
