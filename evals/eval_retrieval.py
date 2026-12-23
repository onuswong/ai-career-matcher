import json
from pathlib import Path


def compute_recall_at_k(retrieved_ids: list[str], expected_id: str, k: int = 3) -> float:
    return 1.0 if expected_id in retrieved_ids[:k] else 0.0


def run_benchmark(cases_path: str = "evals/golden_cases.json") -> None:
    cases = json.loads(Path(cases_path).read_text(encoding="utf-8"))
    hits = [compute_recall_at_k(c["retrieved_ids"], c["expected_doc_id"], k=3) for c in cases]
    recall_at_3 = sum(hits) / len(hits) if hits else 0.0
    print(f"Evaluated {len(cases)} cases | Recall@3: {recall_at_3:.2%}")


if __name__ == "__main__":
    run_benchmark()