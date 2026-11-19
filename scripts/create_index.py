import os
from pathlib import Path

from dotenv import load_dotenv
from pinecone import Pinecone

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

INDEX_NAME = os.environ["PINECONE_INDEX"]
VECTOR_FIELD = "embedding"  # contract: embed_lore.py writes it, knowledge-tools searches it
DIMENSION = 1536            # must match text-embedding-3-small; can't change after creation

SCHEMA = {
    "fields": {
        VECTOR_FIELD: {"type": "dense_vector", "dimension": DIMENSION, "metric": "cosine"},
    }
}
DEPLOYMENT = {"deployment_type": "managed", "cloud": "aws", "region": "us-east-1"}


def main() -> None:
    pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])  # fail closed if missing

    if pc.indexes.exists(INDEX_NAME):
        print(f"Index '{INDEX_NAME}' already exists")
    else:
        pc.indexes.create(name=INDEX_NAME, schema=SCHEMA, deployment=DEPLOYMENT)
        print(f"Created index '{INDEX_NAME}'")

    index = pc.indexes.describe(INDEX_NAME)
    field = index.schema.fields[VECTOR_FIELD]
    print(f"host={index.host} ready={index.status.ready} "
          f"{VECTOR_FIELD}: dim={field.dimension} metric={field.metric}")


if __name__ == "__main__":
    main()