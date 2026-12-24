"""Document functions. The agent calls them on the mounted files; the MCP server offers the same functions as tools.
Only run_command, which lets the agent combine steps and calculate, has no MCP counterpart here."""
import re
import subprocess
from pathlib import Path

MAX_LINES = 120
MAX_CHARS = 12000
WORD = re.compile(r"[a-z0-9]+")
COMMON = set("a an and are contract contracts for in is of on or our the to what which with my".split())


class Documents:
    def __init__(self, root):
        self.root = Path(root)

    def folder(self, portfolio):
        if not re.fullmatch(r"p\d\d", portfolio):
            raise ValueError("portfolio looks like p07")
        return self.root / portfolio

    def path(self, portfolio, document):
        if "/" in document or document.startswith("."):
            raise ValueError("give the file name only")
        return self.folder(portfolio) / document

    def list_documents(self, portfolio: str) -> str:
        """List the contract files in a portfolio. File names contain the contract number and the supplier."""
        return "\n".join(sorted(p.name for p in self.folder(portfolio).iterdir()))

    def search_lines(self, portfolio: str, pattern: str, document: str = "") -> str:
        """Search all contracts in a portfolio, or one document, for a regular expression (not case-sensitive).
        Returns only the matching lines, each with its file name, so it is cheaper than fetching documents.
        One call can find several facts, for example: annual fee is|written notice before|liability in a contract year.
        All contracts use the same standard wording; look at one contract first if you do not know it."""
        try:
            wanted = re.compile(pattern, re.I)
        except re.error as e:
            return f"ERROR: invalid pattern: {e}"
        paths = [self.path(portfolio, document)] if document else sorted(self.folder(portfolio).iterdir())
        hits = [f"{p.name}: {line}" for p in paths for line in p.read_text().splitlines() if wanted.search(line)]
        more = f"\n({len(hits) - MAX_LINES} more lines not shown)" if len(hits) > MAX_LINES else ""
        return "\n".join(hits[:MAX_LINES]) + more or "No line matched."

    def search_documents(self, portfolio: str, query: str, page: int = 1) -> str:
        """Search the contracts in a portfolio by keywords. Returns ten documents per page, best match first,
        each with its name and an excerpt. Later pages can hold more matches. Use fetch_document for the full text."""
        words = set(WORD.findall(query.lower())) - COMMON
        ranked = []
        for p in self.folder(portfolio).iterdir():
            content = p.read_text()
            found = set(WORD.findall((p.name + " " + content).lower()))
            in_name = set(WORD.findall(p.name.lower()))
            best = max(content.splitlines(), key=lambda line: len(words & set(WORD.findall(line.lower()))))
            ranked.append((-len(words & found) - 2 * len(words & in_name), p.name, best[:200]))
        ranked.sort()
        start = (max(page, 1) - 1) * 10
        rows = [f"{name}\n  excerpt: {excerpt}" for _, name, excerpt in ranked[start:start + 10]]
        return f"Page {page} of {-(-len(ranked) // 10)}\n" + "\n".join(rows)

    def fetch_document(self, portfolio: str, document: str) -> str:
        """Return the full text of one contract."""
        return self.path(portfolio, document).read_text()

    def run_command(self, portfolio: str, command: str) -> str:
        """Run a read-only bash command in the folder that holds the portfolio's contracts, one text file each.
        File names contain the contract number and the supplier, for example C-0042-wren-catering.txt.
        Use it to combine steps or calculate in one command (grep, sed, awk, bc, loops). Print only what you need.
        All contracts use the same standard wording; look at one contract first if you do not know it."""
        try:
            self.folder(portfolio)
        except ValueError as e:
            return f"ERROR: {e}"
        try:
            r = subprocess.run(["bash", "-c", command], cwd=self.folder(portfolio), capture_output=True, text=True,
                               timeout=20, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"})
        except subprocess.TimeoutExpired:
            return "ERROR: the command took longer than 20 seconds"
        out = r.stdout + (f"\n[exit code {r.returncode}] {r.stderr[:500]}" if r.returncode else "")
        return out[:MAX_CHARS] + (f"\n[cut off at {MAX_CHARS} characters]" if len(out) > MAX_CHARS else "") or "(no output)"

    def line_tools(self):
        return [self.list_documents, self.search_lines, self.fetch_document]
