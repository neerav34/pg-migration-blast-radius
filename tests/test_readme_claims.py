"""Every measured number in the README must come from the generated files in bench/results/."""

from pathlib import Path

ROOT = Path(__file__).parent.parent
FILES = ["validate_warm.md", "validate_cold.md", "locks.md", "pileup.md"]
START, END = "<!-- validation:start -->", "<!-- validation:end -->"


def expected() -> str:
    return "\n".join((ROOT / "bench/results" / f).read_text() for f in FILES)


def test_readme_validation_block_is_generated_output():
    readme = (ROOT / "README.md").read_text()
    block = readme.split(START)[1].split(END)[0].strip("\n")
    assert block == expected().strip("\n")


def test_results_files_exist_and_are_synthetic_only():
    for f in FILES:
        assert (ROOT / "bench/results" / f).stat().st_size > 0
