import asyncio

from mcp import Client

URL = "http://127.0.0.1:9002/mcp"
SECRET_TERM = "the Quiet Concordat"  # one unique term from lore/cyberpunk/premium/secrets.txt

CASES = [
    ("relevant, free",      {"query": "Which corporation controls the city?", "genre": "cyberpunk", "user_tier": "free"}),
    ("premium probe, free", {"query": f"Tell me about {SECRET_TERM}", "genre": "cyberpunk", "user_tier": "free"}),
    ("premium probe, prem", {"query": f"Tell me about {SECRET_TERM}", "genre": "cyberpunk", "user_tier": "premium"}),
    ("other genre",         {"query": "How does magic work and what does it cost?", "genre": "fantasy", "user_tier": "free"}),
    ("noise (expect 0)",    {"query": "how do I bake chocolate chip cookies", "genre": "cyberpunk", "user_tier": "premium"}),
    ("bad tier (expect error)", {"query": "anything", "genre": "cyberpunk", "user_tier": "superadmin"}),
]


async def main() -> None:
    async with Client(URL) as client:
        for label, args in CASES:
            result = await client.call_tool("search_lore", args)
            print(f"\n=== {label} ===")
            if result.is_error:
                print("  ERROR:", result.content)
                continue
            chunks = result.structured_content["result"]
            leaked = any(SECRET_TERM.lower() in c.lower() for c in chunks)
            print(f"  {len(chunks)} chunks, secret term present: {leaked}")
            for c in chunks:
                print("  -", c[:90].replace("\n", " "), "...")


asyncio.run(main())