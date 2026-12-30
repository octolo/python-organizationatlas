"""What the sources that publish the BODACC share."""

from typing import Any

from . import text


def bodacc_pdf(record: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return the official BODACC unit PDF URL and filename when one is published."""
    published = text(record.get("ispdf_unitaire"))
    if not published or published.lower() not in {"oui", "yes", "1", "true"}:
        return None, None
    bulletin = text(record.get("publicationavis"))
    parution = text(record.get("parution"))
    dateparution = text(record.get("dateparution"))
    notice = record.get("numeroannonce")
    folder = record.get("pdf_parution_subfolder")
    if not bulletin or not parution or not dateparution or notice in (None, "") or folder in (None, ""):
        return None, None
    filename = f"BODACC_{bulletin}_PDF_Unitaire_{parution}_{int(notice):05d}.pdf"
    url = (
        "https://www.bodacc.fr/telechargements/COMMERCIALES/PDF/"
        f"{bulletin}/{dateparution[:4]}/{parution}/{folder}/{filename}"
    )
    return url, filename
