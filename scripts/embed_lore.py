import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI
from pinecone import Pinecone

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

LORE_DIR = ROOT / "lore"
INDEX_NAME = os.environ["PINECONE_INDEX"]
VECTOR_FIELD = "embedding"                 # must match create_index.py
EMBED_MODEL = "text-embedding-3-small"     # 1536 dims, must match the index
TARGET_WORDS = 200
VALID_TIERS = {"free", "premium"}


def chunk_paragraphs(text: str, target: int = TARGET_WORDS) -> list[str]:
    """Pack whole paragraphs into chunks of roughly `target` words."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current: list[str] = []
    count = 0
    for para in paragraphs:
        words = len(para.split())
        if current and count + words > target:
            chunks.append("\n\n".join(current))
            current, count = [], 0
        current.append(para)
        count += words
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def load_records() -> dict[str, list[dict]]:
    """Walk lore/<genre>/<tier>/<doc>.txt -> {genre: [record, ...]} (no vectors yet)."""
    by_genre: dict[str, list[dict]] = {}
    for path in sorted(LORE_DIR.glob("*/*/*.txt")):
        genre, tier, doc = path.parent.parent.name, path.parent.name, path.stem
        if tier not in VALID_TIERS:
            sys.exit(f"Invalid tier folder '{tier}' in {path} (expected {VALID_TIERS})")
        for i, chunk in enumerate(chunk_paragraphs(path.read_text(encoding="utf-8"))):
            by_genre.setdefault(genre, []).append({
                "_id": f"{doc}-{i}",
                "text": chunk,
                "document": doc,
                "tier_required": tier,
                "chunk_index": i,
            })
    return by_genre


def main() -> None:
    by_genre = load_records()
    total = sum(len(r) for r in by_genre.values())

    for genre, records in by_genre.items():
        for r in records:
            print(f"[{genre}] {r['_id']:<24} {r['tier_required']:<8} {len(r['text'].split())} words")
    print(f"{total} chunks across {len(by_genre)} genres")

    if "--dry-run" in sys.argv:
        return

    openai_client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])

    with pc.index(name=INDEX_NAME) as index:
        for genre, records in by_genre.items():
            response = openai_client.embeddings.create(
                model=EMBED_MODEL, input=[r["text"] for r in records]
            )
            # Embeddings come back in input order; attach each to its record.
            for record, item in zip(records, response.data, strict=True):
                record[VECTOR_FIELD] = item.embedding
            index.documents.upsert(namespace=genre, documents=records)
            print(f"Upserted {len(records)} chunks into namespace '{genre}'")


if __name__ == "__main__":
    main()