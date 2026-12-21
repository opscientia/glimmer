#!/usr/bin/env python3
"""End-to-end demo of the retrieval adapter, stdlib-only.

Indexes three synthetic `reference` nodes, retrieves against a hypothesis query with the
reference Bm25Retriever, emits a protocol-conformant `finding`, writes a Glimmer
graph under rokb/, and validates it.

    cd examples/retrieval-adapter
    python demo.py
    python ../../glimmer/tools/validate.py rokb/

This is the literature-scout loop step from docs/agentic-loop.md, exercised with
no infrastructure. Swap Bm25Retriever for a Haystack/agentic-rag backend and the
rest of this script is unchanged.
"""

import hashlib
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT.parent.parent))

from glimmer.tools.retrieval import finding_from_retrieval  # noqa: E402
from glimmer.tools.sync import sync_rokb  # noqa: E402
from bm25_retriever import Bm25Retriever  # noqa: E402

NOW = "2026-06-02T00:00:00Z"
ROKB = ROOT / "rokb"

# A small literature corpus already present in the graph as `reference` nodes.
# In a real loop these are emitted by the literature scout walking PubMed/OpenAlex.
PUBS = [
    {
        "id": "publication-smith-2021",
        "name": "Amygdala reactivity to emotional film predicts later aggression",
        "description": "Longitudinal fMRI study linking adolescent amygdala BOLD "
        "response during naturalistic emotional film to violence outcomes in "
        "emerging adulthood.",
    },
    {
        "id": "publication-jones-2019",
        "name": "Prefrontal-amygdala connectivity and emotion regulation",
        "description": "Resting-state and task connectivity between prefrontal cortex "
        "and amygdala as a modulator of emotional response.",
    },
    {
        "id": "publication-lee-2020",
        "name": "Cerebellar contributions to motor timing",
        "description": "Unrelated control: cerebellar role in millisecond motor timing "
        "tasks, no emotion or aggression content.",
        "concept": "concept-cerebellar-timing",
    },
]

QUERY = "amygdala emotional film predicts violence outcome"

# The research question the literature scout is gathering evidence for. In the
# agentic loop (docs/agentic-loop.md) the author writes this concept down first;
# the retrieval-emitted finding then points back at it via `addresses-concept`.
CONCEPT = {
    "id": "concept-emofilm-violence-outcome",
    "statement": "Naturalistic emotional-film fMRI in adolescence prospectively "
    "predicts violence outcomes in emerging adulthood.",
    "concept-kind": "hypothesis",
    "status": "under-investigation",
    "falsifiable": True,
}


# A separate question, so the off-topic control paper is connected to something real
# without being misfiled under the hypothesis above.
CONTROL_CONCEPT = {
    "id": "concept-cerebellar-timing",
    "statement": "The cerebellum supports millisecond-scale motor timing.",
    "concept-kind": "hypothesis",
    "status": "under-investigation",
    "falsifiable": True,
}


def hash_body(s: str) -> str:
    return "sha256:" + hashlib.sha256(s.encode()).hexdigest()


def write_node(rel_path: str, frontmatter: dict, body: str = "") -> None:
    path = ROKB / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    frontmatter["provenance-hash"] = hash_body("\n" + body)
    path.write_text("---\n" + yaml.dump(frontmatter, sort_keys=False, allow_unicode=True) + "---\n\n" + body)


def main() -> None:
    (ROKB / "publications").mkdir(parents=True, exist_ok=True)
    (ROKB / "findings").mkdir(parents=True, exist_ok=True)
    (ROKB / "concepts").mkdir(parents=True, exist_ok=True)

    # the research questions, written down first
    for concept, name in ((CONCEPT, "EmoFilm → violence outcome"), (CONTROL_CONCEPT, "Cerebellar motor timing")):
        write_node(
            f"concepts/{concept['id']}.md",
            {
                "id": concept["id"], "type": "concept", "name": name,
                "created": NOW, "modified": NOW, "statement": concept["statement"],
                "concept-kind": concept["concept-kind"], "status": concept["status"],
                "falsifiable": concept["falsifiable"], "edges": [],
            },
            concept["statement"],
        )

    for pub in PUBS:
        write_node(
            f"publications/{pub['id']}.md",
            {
                "id": pub["id"], "type": "reference", "name": pub["name"],
                "created": NOW, "modified": NOW, "ref-kind": "paper", "edges": [{"type": "addresses-concept", "target": pub.get("concept", CONCEPT["id"])}],
            },
            pub["description"],
        )

    retriever = Bm25Retriever()
    retriever.index(PUBS)
    result = retriever.retrieve(QUERY, k=8)

    print(f"query: {QUERY!r}")
    for p in result.passages:
        print(f"  {p.score:6.3f}  {p.source_node_id}")

    finding = finding_from_retrieval(
        finding_id="finding-h1-prior-lit",
        interpretation="Prior literature supports an amygdala-emotional-film → "
        "violence-outcome link as a testable hypothesis.",
        result=result,
        model_identifier="anthropic/claude-opus-4",
        timestamp=NOW,
        concept_id=CONCEPT["id"],  # links the finding to the research question
    )
    write_node("findings/finding-h1-prior-lit.md",
               {**finding, "name": "H1 prior-literature finding", "created": NOW, "modified": NOW})

    # `sync` compiles edges and hashes into the index that `query` and `doctor` read.
    (ROKB / "_glimmer-index.json").write_text(json.dumps(
        {"schema": "glimmer/v0.9.1", "dataset-name": "retrieval-adapter-demo", "nodes": []}))
    result = sync_rokb(ROKB, check=False)

    print(f"\nwrote {result['node-count'] if 'node-count' in result else 'all'} nodes to {ROKB}")
    print("validate with: glimmer doctor rokb/ --strict")


if __name__ == "__main__":
    main()
