"""
scripts/fetch/inspect_schema.py

Recursively walk any saved JSON file from data/historical/ and print every
field path, its data type, and a sample value.  Run this after a first fetch
against the free trial to confirm all expected fields are present before
building the join layer.

Handles: dict, list-of-dicts, list-of-scalars, null, nested dicts.
For arrays it inspects the FIRST non-null element only (to keep output
readable when arrays have hundreds of records).

Usage:
  python scripts/fetch/inspect_schema.py --file data/historical/2024/2024-08-01/gameinfo.json
  python scripts/fetch/inspect_schema.py --file data/stadiums.json
  python scripts/fetch/inspect_schema.py --file data/historical/2024/2024-08-01/lineups.json --max-depth 4
"""

import argparse
import json
from pathlib import Path


def _truncate(value: object, max_len: int = 80) -> str:
    """Return a short, printable representation of a value."""
    s = repr(value)
    return s if len(s) <= max_len else s[:max_len - 3] + "..."


def walk(node: object, prefix: str, depth: int, max_depth: int) -> None:
    """
    Recursively print every field path.

    prefix   : dot-path built so far (e.g. "PregameOdds[0].HomeMoneyLine")
    depth    : current recursion depth (starts at 0)
    max_depth: stop recursing deeper than this
    """
    if depth > max_depth:
        print(f"  {prefix}  <truncated — increase --max-depth to see deeper>")
        return

    if isinstance(node, dict):
        for key, val in node.items():
            child_prefix = f"{prefix}.{key}" if prefix else key
            walk(val, child_prefix, depth + 1, max_depth)

    elif isinstance(node, list):
        if not node:
            # Empty list — report it but nothing to recurse into
            print(f"  {prefix}  list[]  <empty>")
            return

        # Find first non-null element to inspect
        first = next((item for item in node if item is not None), None)
        if first is None:
            print(f"  {prefix}  list[{len(node)}]  <all null>")
            return

        if isinstance(first, dict):
            # List-of-objects: show [0] element, mark list length
            walk(first, f"{prefix}[0]", depth + 1, max_depth)
        else:
            # List of scalars (e.g. list of strings/numbers)
            type_name = type(first).__name__
            print(f"  {prefix}  list[{len(node)}] of {type_name}  e.g. {_truncate(first)}")

    else:
        # Scalar leaf
        type_name = type(node).__name__ if node is not None else "null"
        value_str = _truncate(node) if node is not None else "null"
        print(f"  {prefix}  ({type_name})  {value_str}")


def inspect(file_path: Path, max_depth: int) -> None:
    raw = file_path.read_text(encoding="utf-8")
    data = json.loads(raw)

    print(f"\n══ {file_path} ══════════════════════════════════════════════════")

    if isinstance(data, list):
        if not data:
            print("  <empty list — no records>")
            return
        print(f"  Root: list of {len(data)} record(s). Inspecting [0]:\n")
        walk(data[0], "", 0, max_depth)
    elif isinstance(data, dict):
        print("  Root: dict\n")
        walk(data, "", 0, max_depth)
    else:
        print(f"  Root: {type(data).__name__}  {_truncate(data)}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Recursively print all field paths in a saved JSON file"
    )
    parser.add_argument(
        "--file", required=True,
        help="Path to a JSON file (relative to project root or absolute)"
    )
    parser.add_argument(
        "--max-depth", type=int, default=5,
        help="Maximum recursion depth for nested objects (default: 5)"
    )
    args = parser.parse_args()

    # Resolve path relative to project root (two levels up from this file)
    project_root = Path(__file__).resolve().parent.parent.parent
    file_path = Path(args.file)
    if not file_path.is_absolute():
        file_path = project_root / file_path

    if not file_path.exists():
        print(f"[error] file not found: {file_path}")
        return

    inspect(file_path, args.max_depth)


if __name__ == "__main__":
    main()
