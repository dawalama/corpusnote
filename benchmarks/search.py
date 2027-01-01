"""Run with PYTHONPATH=src python benchmarks/search.py [page-count]."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import sys

from corpusnote import MarkdownScanIndex, open_corpus, search


def benchmark(size: int):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        corpus = open_corpus(
            "bench",
            markdown_root=root / "vaults",
            qmd_config=root / "config",
            qmd_cache=root / "cache",
        )
        for n in range(size):
            (corpus.root / f"note-{n}.md").write_text(
                f"---\ntitle: Note {n}\nkind: note\nstatus: active\n---\n"
                + "Project notes and deployment results. " * 50,
                encoding="utf8",
            )
        index = MarkdownScanIndex(cache_size=size)
        for label in ["cold", "warm", "one edit"]:
            if label == "one edit":
                (corpus.root / "note-0.md").write_text("unique_marker", encoding="utf8")
            start = perf_counter()
            hits = search(corpus, "unique_marker", index=index)
            duration = perf_counter() - start
            assert len(hits) == int(label == "one edit")
            print(f"{size} pages {label} {duration:.3f}s")


if __name__ == "__main__":
    benchmark(int(sys.argv[1]) if len(sys.argv) > 1 else 1000)
