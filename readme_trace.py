"""Offline checks for repository-local Markdown references."""
import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from difflib import get_close_matches
from pathlib import Path
from urllib.parse import unquote

from markdown_it import MarkdownIt

MARKDOWN = {".md", ".markdown"}
SKIP = {".git", ".venv", "node_modules", "__pycache__", "build", "dist"}
PARSER = MarkdownIt("commonmark").enable(["table", "strikethrough"])


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    target: str
    reason: str
    suggestion: str = ""


def parse(path):
    """Return heading IDs and (line, destination) pairs in document order."""
    tokens = PARSER.parse(path.read_text(encoding="utf-8-sig"))
    ids, links = set(), []
    for index, block in enumerate(tokens):
        if block.type != "inline":
            continue
        line = block.map[0] + 1 if block.map else 1
        text = []
        for child in block.children or []:
            if child.type in ("softbreak", "hardbreak"):
                line += 1
                text.append(" ")
            elif child.type in ("text", "code_inline"):
                text.append(child.content)
            elif child.type == "link_open":
                links.append((line, child.attrs["href"]))
            elif child.type == "image":
                links.append((line, child.attrs["src"]))
        if index and tokens[index - 1].type == "heading_open":
            base = re.sub(r"[^\w -]", "", "".join(text).strip().lower()).replace(" ", "-")
            slug = base
            number = 0
            while slug in ids:
                number += 1
                slug = f"{base}-{number}"
            ids.add(slug)
    return ids, links


def tracked_paths(root):
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--", "."],
        capture_output=True, check=True,
    )
    paths = {Path(os.fsdecode(s)) for s in result.stdout.split(b"\0") if s}
    return paths | {p for path in paths for p in path.parents}


def closest(name, values):
    return next(iter(get_close_matches(name, sorted(values), n=1, cutoff=0.58)), "")


def audit(root, tracked=False):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Pass a directory containing Markdown files")
    allowed = tracked_paths(root) if tracked else None
    documents, listings, findings = {}, {}, []
    count = checked = 0

    def document(path):
        if path not in documents:
            documents[path] = parse(root / path)
        return documents[path]

    def check(source, raw):
        dest, _, fragment = raw.partition("#")
        dest = unquote(dest.split("?", 1)[0])
        anchor = unquote(fragment)
        path = Path() if dest.startswith("/") else source.parent
        if not dest:
            path = source
        parts = dest.split("/")
        for index, part in enumerate(parts):
            if part in ("", "."):
                continue
            if part == "..":
                if path == Path():
                    return "outside root", ""
                path = path.parent
                continue
            if "\\" in part or "\x00" in part or ":" in part:
                return "unsupported path", ""
            if path not in listings:
                listings[path] = {f.name for f in (root / path).iterdir()}
            names = listings[path]
            if part not in names:
                case_match = next((n for n in sorted(names) if n.casefold() == part.casefold()), "")
                if case_match:
                    return "wrong case", case_match
                return "missing path", closest(part, names)
            path /= part
            if (root / path).is_symlink():
                return "symlink", ""
            if index < len(parts) - 1 and not (root / path).is_dir():
                return "not a directory", ""
        target = root / path
        if not target.is_file() and not target.is_dir():
            return "missing path", ""
        if allowed is not None and path not in allowed:
            return "untracked", ""
        if anchor and target.is_file() and path.suffix.lower() in MARKDOWN:
            ids, _ = document(path)
            if anchor not in ids:
                hint = closest(anchor, ids)
                return "missing heading", "#" + hint if hint else ""
        return None

    def fail(error):
        raise error

    for directory, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not (Path(directory) / d).is_symlink())
        for name in sorted(files):
            file = Path(directory) / name
            if file.suffix.lower() not in MARKDOWN or file.is_symlink() or not file.is_file():
                continue
            source = file.relative_to(root)
            if allowed is not None and source not in allowed:
                continue
            count += 1
            _, links = document(source)
            for line, raw in links:
                if re.match(r"^(?:[a-zA-Z][a-zA-Z0-9+.\-]*:|//)", raw):
                    continue
                checked += 1
                try:
                    problem = check(source, raw)
                except NotADirectoryError:
                    problem = ("not a directory", "")
                if problem:
                    findings.append(Finding(source.as_posix(), line, raw, *problem))
    return count, checked, findings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=".", help="repository directory")
    parser.add_argument("--tracked", action="store_true", help="require paths in the Git index")
    parser.add_argument("--json", action="store_true", help="write a JSON report")
    args = parser.parse_args(argv)
    try:
        files, links, findings = audit(args.root, args.tracked)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"readme-trace: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(dict(files=files, links=links, findings=[asdict(f) for f in findings])))
    else:
        for f in findings:
            hint = f" (try {f.suggestion!r})" if f.suggestion else ""
            print(f"{f.file}:{f.line}: {f.reason}: {f.target!r}{hint}")
        print(f"{files} Markdown files, {links} local references, {len(findings)} findings")
    return int(bool(findings))


if __name__ == "__main__":
    sys.exit(main())
