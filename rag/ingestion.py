"""Du PDF aux chunks. Extraction et découpage repris de V2 ; nouveau : le contrôle de qualité."""
import os
from rag.identity import chunk_id
from rag.financial_tables import extract_table_rows
from rag.quality import page_quality


def split_tokens(text, tokenizer, size=260, overlap=40):
    if not 0 <= overlap < size <= 500:
        raise ValueError("0 <= overlap < size <= 500")
    offsets = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True,
                        verbose=False)["offset_mapping"]
    pieces = []
    for start in range(0, len(offsets), size - overlap):
        end = min(start + size, len(offsets))
        pieces.append(text[offsets[start][0]:offsets[end - 1][1]])
        if end == len(offsets):
            break
    return pieces


def extract_pages(data, *, diagnostics=None, ocr_language=None, heartbeat=None):
    """Extraction native d'abord, OCR seulement si la page n'est pas exploitable.
    Le diagnostic et les lignes structurées conservent les numéros des pages d'origine.
    OCR_LANGUAGES peut être configuré (fra+eng par défaut ; ara si installé).
    """
    import pymupdf
    stats = diagnostics if diagnostics is not None else {}
    stats.update(ocr_recovered=[], ocr_failed=[], table_rows={})
    language = ocr_language or os.getenv("OCR_LANGUAGES", "fra+eng")
    pages = []
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        for number, page in enumerate(pdf, 1):
            if heartbeat:
                heartbeat()
            text = page.get_text(sort=True)
            if page_quality(text) == "ok":
                rows = extract_table_rows(page)
                if rows:
                    stats["table_rows"][number] = rows
            else:
                try:
                    # full=True : récupère aussi les polices corrompues et les scans complets.
                    tp = page.get_textpage_ocr(language=language, dpi=200, full=True)
                    recovered = page.get_text(textpage=tp, sort=True)
                    if page_quality(recovered) == "ok":
                        text = recovered
                        stats["ocr_recovered"].append(number)
                    else:
                        stats["ocr_failed"].append(number)
                except (RuntimeError, ValueError, OSError):
                    # Tesseract ou sa langue peuvent manquer : ne jamais perdre les autres pages.
                    stats["ocr_failed"].append(number)
            pages.append((number, text))
    return pages


def check_pages(pages):
    """Sépare les pages lisibles de celles à passer à l'OCR."""
    readable, ocr_pages = [], []
    for page, text in pages:
        if page_quality(text) == "ok":
            readable.append((page, text))
        else:
            ocr_pages.append(page)
    return readable, ocr_pages


def build_chunks(document_id, pages, tokenizer, table_rows=None):
    """Le découpage reste page par page : modifier une page ne change pas les chunks des autres."""
    chunks = []
    table_rows = table_rows or {}
    for page, text in pages:
        text = text.replace("\x00", "").strip()              # PostgreSQL refuse le caractère nul
        pieces = split_tokens(text, tokenizer)
        # Une ligne structurée est autonome : ne pas séparer le libellé de sa valeur.
        for row in table_rows.get(page, []):
            if len(tokenizer.encode("passage: " + row)) <= 500:
                pieces.append(row)
        for part, piece in enumerate(pieces, 1):
            chunks.append({"chunk_id": chunk_id(document_id, piece), "page": page, "part": part, "text": piece,
                           "tokens": len(tokenizer.encode("passage: " + piece))})
    return chunks
