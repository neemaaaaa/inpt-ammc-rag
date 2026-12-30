"""Tests des améliorations du TP : PDF synthétiques, aucune API externe."""
from datetime import date, datetime, timedelta, timezone

import pymupdf
import pytest

from conftest import FakeTokenizer, add, make_pdf, page
from eval.quality import meets_reference
from rag import catalogue
from rag.chronology import chronological_rank, title_stage
from rag.conversation import rag_turn
from rag.financial_tables import structured_rows
from rag.generation import ABSTAIN
from rag.ingestion import build_chunks, check_pages, extract_pages
from rag.job_monitor import health
from rag.retrieval import Retriever


def test_native_and_scanned_page_keep_original_page(monkeypatch):
    # Page 2 est une image raster : le texte ne peut venir que de l'OCR.
    monkeypatch.setenv("OCR_LANGUAGES", "eng")
    raster = pymupdf.open()
    source = raster.new_page()
    source.insert_text((25, 55), "Fictivia EBITDA is 438 million dirhams. This is the financial report for 2025.", fontsize=14)
    pixmap = source.get_pixmap(matrix=pymupdf.Matrix(2, 2))
    doc = pymupdf.open()
    doc.new_page().insert_text((30, 60), page("mine"))
    scan = doc.new_page()
    scan.insert_image(scan.rect, pixmap=pixmap)
    assert not scan.get_text()
    diagnostics = {}
    pages = extract_pages(doc.tobytes(), diagnostics=diagnostics)
    readable, unreadable = check_pages(pages)
    assert unreadable == [] and diagnostics["ocr_recovered"] == [2]
    assert "438 million" in dict(readable)[2]
    hits = build_chunks("doc", readable, FakeTokenizer())
    assert any(h["page"] == 2 and "438 million" in h["text"] for h in hits)


def test_ocr_failure_keeps_the_readable_page(monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("Tesseract indisponible")
    monkeypatch.setattr(pymupdf.Page, "get_textpage_ocr", unavailable)
    diagnostics = {}
    pages = extract_pages(make_pdf(page("mine"), ""), diagnostics=diagnostics)
    assert check_pages(pages)[1] == [2]
    assert diagnostics["ocr_failed"] == [2]


def test_financial_rows_keep_adjusted_and_unadjusted_separate():
    rows = list(structured_rows(["Indicateur", "2024", "2025"],
        [["Résultat net non ajusté", "532", "6968"], ["Résultat net ajusté", "1120", "1320"]], "en MDH"))
    assert "Résultat net non ajusté | 2025 | Unité : MDH | Valeur : 6968" in rows
    assert "Résultat net ajusté | 2025 | Unité : MDH | Valeur : 1320" in rows
    assert not list(structured_rows(["Indicateur", "", ""], [["Résultat net", "1", "2"]]))


def test_real_pdf_table_is_indexable_without_losing_native_text():
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((50, 55), "Compte de résultat consolidé en MDH")
    for x in [50, 300, 390, 480]:
        pg.draw_line((x, 75), (x, 165))
    for y in [75, 105, 135, 165]:
        pg.draw_line((50, y), (480, y))
    for y, row in zip([95, 125, 155], [["Indicateur", "2024", "2025"],
                                      ["Résultat net non ajusté", "532", "6968"],
                                      ["Résultat net ajusté", "1120", "1320"]]):
        for x, value in zip([55, 305, 395], row):
            pg.insert_text((x, y), value)
    diagnostics = {}
    pages = extract_pages(doc.tobytes(), diagnostics=diagnostics)
    chunks = build_chunks("doc", check_pages(pages)[0], FakeTokenizer(), diagnostics["table_rows"])
    assert len(chunks) == 5 and all(h["page"] == 1 for h in chunks)
    assert any(h["text"] == "Résultat net non ajusté | 2025 | Unité : MDH | Valeur : 6968" for h in chunks)
    assert any("Compte de résultat consolidé" in h["text"] for h in chunks)


def test_temporal_ranking_distinguishes_two_stages_and_preserves_relevance():
    old = {"doc_id": "accord", "title": "Accord pour la cession Oumejrane", "issuer_id": 1,
           "published_at": date(2024, 10, 17)}
    new = {"doc_id": "finalisation", "title": "Finalisation de la cession Oumejrane", "issuer_id": 1,
           "published_at": date(2025, 1, 8)}
    unrelated = {"doc_id": "autre", "title": "Finalisation acquisition clinique", "issuer_id": 2,
                 "published_at": date(2026, 6, 30)}
    candidates = [unrelated, old, new]
    assert title_stage(old["title"]) == "announced"
    assert title_stage(new["title"]) == "completed"
    ranked = chronological_rank("Qui a acquis la mine Oumejrane ?", candidates, 2)
    assert [h["doc_id"] for h in ranked] == ["finalisation", "accord"]
    ranked = chronological_rank("Quel acheteur dans l'accord initial Oumejrane ?", candidates, 2)
    assert [h["doc_id"] for h in ranked] == ["accord", "finalisation"]
    assert chronological_rank("Que vaut le résultat net ?", candidates, 1) == [unrelated]
    assert chronological_rank("Quel accord pour Oumejrane en 2024 ?", candidates, 1) == [old]


def test_queue_health_distinguishes_delay_and_failure():
    now = datetime.now(timezone.utc)
    queued = {"created_at": now - timedelta(minutes=30), "status": "queued"}
    assert health(queued, now, queue_minutes=15)[1] == "En attente prolongée"
    running = {**queued, "status": "running", "heartbeat_at": now - timedelta(minutes=1)}
    assert health(running, now, running_minutes=10)[1] == "Traitement long"
    running["heartbeat_at"] = now - timedelta(minutes=20)
    assert health(running, now, running_minutes=10)[1] == "Sans signe de vie"
    assert health({**queued, "status": "failed"}, now)[1] == "Échec"


class Scripted:
    def __init__(self, answer):
        self.answer = answer

    def ask_llm(self, messages, **kwargs):
        return self.answer, {"input_tokens": 8, "output_tokens": 5}


def test_fictivia_response_and_source_across_versions(setup):
    db, storage, store, worker = setup
    doc = "fictivia"
    old = make_pdf(page("Introduction générale"), page("mine") + " EBITDA : 412 MDH.")
    new = make_pdf(page("Introduction générale"), page("Notes méthodologiques"), page("mine") + " EBITDA : 438 MDH.")
    add(db, storage, doc, old)
    worker.run()

    def verify(value, version, number):
        result = rag_turn("Quel EBITDA de la mine Fictivia ?", [], Retriever(db, store),
                          Scripted(f"L'EBITDA est de {value} [1]."), top_k=1, rewrite=False)
        expected = {"value": value, "doc_id": doc, "version": version, "page": number}
        assert meets_reference(result["answer"], result["hits"], expected)

    verify("412 MDH", 1, 2)
    add(db, storage, doc, new)
    verify("412 MDH", 1, 2)    # v2 en attente : l'ancienne version reste la seule source
    worker.run()
    verify("438 MDH", 2, 3)
    catalogue.withdraw_document(db, doc)
    result = rag_turn("Quel EBITDA de la mine Fictivia ?", [], Retriever(db, store),
                      Scripted("Ne doit pas être appelé."), top_k=1, rewrite=False)
    assert meets_reference(result["answer"], result["hits"], {"abstain": True})


def test_failed_job_retry_once_without_duplicates(setup):
    db, storage, store, worker = setup
    saved = add(db, storage, "doc", make_pdf(page("mine")))
    real = store.add
    def failing(*args):
        raise RuntimeError("panne simulée")
    store.add = failing
    worker.run()
    v = saved["version_id"]
    assert db.row("select status from versions where id=%s", (v,))["status"] == "failed"
    assert catalogue.retry_failed_version(db, v)
    assert not catalogue.retry_failed_version(db, v)
    assert db.row("select count(*) as n from jobs where status in ('queued','running')")["n"] == 1
    store.add = real
    assert worker.run() == 1 and store.count() == 1
    assert not catalogue.retry_failed_version(db, v)


def test_selective_reextraction_keeps_current_version(setup):
    db, storage, store, worker = setup
    add(db, storage, "doc", make_pdf(page("mine")))
    worker.run()
    assert catalogue.reprocess_document(db, "doc")
    assert not catalogue.reprocess_document(db, "doc")
    versions = db.rows("select number, sha256, storage_path from versions order by number")
    assert len(versions) == 2 and versions[0]["sha256"] == versions[1]["sha256"]
    assert versions[0]["storage_path"] == versions[1]["storage_path"]
    assert Retriever(db, store).search_dense("mine", 1)[0]["version"] == 1
    assert worker.run() == 1
    assert Retriever(db, store).search_dense("mine", 1)[0]["version"] == 2 and store.count() == 1


def test_financial_ranking_uses_exact_adjustment_and_year():
    from rag.financial_tables import prioritize_rows
    adjusted = {"text": "Résultat net ajusté | 2025 | Unité : MDH | Valeur : 1320"}
    unadjusted = {"text": "Résultat net non ajusté | 2025 | Unité : MDH | Valeur : 6968"}
    old = {"text": "Résultat net non ajusté | 2024 | Unité : MDH | Valeur : 532"}
    other = {"text": "EBITDA non ajusté | 2025 | Unité : MDH | Valeur : 99"}
    hits = [old, other, adjusted, unadjusted]
    assert prioritize_rows("Quel résultat net non ajusté en 2025 ?", hits, 1) == [unadjusted]
    assert prioritize_rows("Quel résultat net ajusté en 2025 ?", hits, 1) == [adjusted]
    assert prioritize_rows("Compare le résultat net ajusté et non ajusté", hits, 1) == [old]
