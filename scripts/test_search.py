import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI
from pinecone import DenseVectorQuery, Pinecone

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

INDEX_NAME = os.environ["PINECONE_INDEX"]
VECTOR_FIELD = "embedding"
EMBED_MODEL = "text-embedding-3-small"

# Fill this with a sentence using 2-3 of the unique terms from lore/cyberpunk/premium/secrets.txt
PREMIUM_PROBE = "who caused the blackout of 2027 and why was did it happen?"

openai_client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])


def search(index, genre: str, query: str, allowed_tiers: list[str], top_k: int = 5) -> list:
    vector = openai_client.embeddings.create(model=EMBED_MODEL, input=query).data[0].embedding
    response = index.documents.search(
        namespace=genre,
        score_by=[DenseVectorQuery(field=VECTOR_FIELD, values=vector)],
        top_k=top_k,
        include_fields=["text", "document", "tier_required"],
        filter={"tier_required": {"$in": allowed_tiers}},
    )
    return response.matches


def show(title: str, matches: list) -> None:
    print(f"\n=== {title} ===")
    if matches:
        print("first match raw:", repr(matches[0])[:300])  # confirms attribute names once
    for m in matches:
        score = getattr(m, "score", None) or getattr(m, "_score", None)
        print(f"  {score!s:<22} {m.id:<24} {m.tier_required}")


with pc.index(name=INDEX_NAME) as index:
    show("1. relevance: corporations (free)",
         search(index, "cyberpunk", "Which corporation controls the city?", ["free"]))
    show("2. RBAC: premium probe as FREE (expect zero premium)",
         search(index, "cyberpunk", PREMIUM_PROBE, ["free"]))
    show("3. control: premium probe as PREMIUM (expect secrets-* near top)",
         search(index, "cyberpunk", PREMIUM_PROBE, ["free", "premium"]))
    show("4. irrelevant query (scores = noise floor for the threshold)",
         search(index, "cyberpunk", "how do I bake chocolate chip cookies", ["free", "premium"]))