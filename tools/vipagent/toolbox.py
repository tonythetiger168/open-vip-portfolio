# Copyright 2026 VIP Portfolio Contributors
# SPDX-License-Identifier: Apache-2.0
"""The agent's tools: catalog search, VIP source reading, a write-only scratch
workspace, and the repository's own open-source checks (elab / smoke / func /
UVM). Every tool is usable without the model too (``vip_agent.py tool ...``).

Safety rules enforced here, not left to the model:
  * reads are limited to this repository (catalog, vips/*.zip, docs, tools);
  * writes go only under the agent workspace (default build/vip_agent/);
  * commands are fixed templates of the repo's own scripts, never free shell,
    and each run needs approval (``confirm`` callback);
  * commercial catalog rows expose public metadata only.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

from .catalog import Catalog, COMMERCIAL_NOTE

MAX_READ_LINES = 600
TAIL_LINES = 120
READABLE_PREFIXES = ("README.md", "NOTICE", "LICENSE", "docs/", "smoke/README.md",
                     "smoke/flatten.py", "smoke/smoke_run.py", "smoke/run_smoke.sh",
                     "tools/", "ci/", ".github/workflows/", "soc/", "ipcheck/",
                     "vip_individual_portfolio.csv", "smoke_report.csv")
CHECKS = ("elab", "smoke", "func", "uvm", "uvm_smoke")


class ToolError(Exception):
    """A tool failed in a way the model should see and can recover from."""


def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required),
            "additionalProperties": False}


TOOL_DEFS = [
    {"name": "catalog_overview",
     "description": "Counts of open and commercial VIPs per protocol category in the "
                    "portfolio catalog. Call first when the user asks what exists.",
     "input_schema": _schema({})},
    {"name": "search_vips",
     "description": "Search the VIP catalog by protocol, VIP name, category or open-ip "
                    "IP name (e.g. 'i2c', 'axi stream', 'DDR5', 'Automotive'). Returns "
                    "name, protocol, category, license, version, smoke status, size "
                    "metrics and download link. Commercial rows carry metadata only.",
     "input_schema": _schema({
         "query": {"type": "string", "description": "Free-text keywords; empty lists all."},
         "category": {"type": "string", "description": "Optional category filter, e.g. AMBA."},
         "include_commercial": {"type": "boolean", "description": "Default true."},
         "limit": {"type": "integer", "description": "Max rows, default 20."}})},
    {"name": "get_vip",
     "description": "Details of one open VIP: catalog metadata, the file tree inside its "
                    "zip and the start of its README.md. Use before reading files.",
     "input_schema": _schema({"name": {"type": "string",
                                       "description": "VIP name like 'UART-VIP' or protocol"}},
                             ["name"])},
    {"name": "read_vip_file",
     "description": "Read a source file from inside an open VIP zip, path relative to "
                    "the VIP root (e.g. 'vip/apb/apb_driver.svh'). Returns numbered lines.",
     "input_schema": _schema({
         "name": {"type": "string"}, "path": {"type": "string"},
         "start_line": {"type": "integer", "description": "1-based, default 1"},
         "max_lines": {"type": "integer", "description": f"default/max {MAX_READ_LINES}"}},
         ["name", "path"])},
    {"name": "grep_vips",
     "description": "Regex search inside one open VIP zip, or all open VIPs with name "
                    "'*'. Optional glob on the path inside the VIP (e.g. '*.svh'). Use "
                    "it to find classes, signals, sequences or checks across VIPs.",
     "input_schema": _schema({
         "name": {"type": "string"}, "pattern": {"type": "string"},
         "glob": {"type": "string"},
         "max_hits": {"type": "integer", "description": "default 50"}},
         ["name", "pattern"])},
    {"name": "read_repo_file",
     "description": "Read a repository file outside the zips: README.md, docs/** (test "
                    "suite, coverage, UVM smoke and RAL reports, CI notes), tools/*.py, "
                    "smoke harness, CI workflow. Returns numbered lines.",
     "input_schema": _schema({
         "path": {"type": "string"},
         "start_line": {"type": "integer"}, "max_lines": {"type": "integer"}},
         ["path"])},
    {"name": "write_workspace_file",
     "description": "Create or overwrite a text file under the agent workspace (default "
                    "build/vip_agent/). Use for generated testbenches, env skeletons, "
                    "Makefiles and notes. Paths are relative to the workspace.",
     "eager_input_streaming": True,
     "input_schema": _schema({"path": {"type": "string"},
                              "content": {"type": "string"}}, ["path", "content"])},
    {"name": "run_check",
     "description": "Run one of the repository's open-source checks and return its "
                    "verdict lines and log tail. check: elab (pyslang strict "
                    "elaboration, also accepts target 'workspace:<subdir>'), smoke "
                    "(iverilog DUT X-check), func (self-checking functional tests), "
                    "uvm (Verilator UVM RAL/agent tests), uvm_smoke (UVM env smoke, "
                    "strict). The VIP zip is extracted to build/vips first if needed. "
                    "Needs the user's approval; UVM builds take minutes.",
     "input_schema": _schema({
         "target": {"type": "string", "description": "VIP name, or workspace:<subdir> for elab"},
         "check": {"type": "string", "enum": list(CHECKS)},
         "test": {"type": "string", "description": "uvm/uvm_smoke: optional test name"},
         "fresh": {"type": "boolean", "description": "re-extract the VIP zip first"}},
         ["target", "check"])},
]


def validate(name, args):
    """Check tool input against its schema (needed with eager input streaming)."""
    spec = next((t for t in TOOL_DEFS if t["name"] == name), None)
    if spec is None:
        raise ToolError(f"unknown tool {name}")
    if not isinstance(args, dict):
        raise ToolError("tool input must be a JSON object")
    sch = spec["input_schema"]
    for k in sch["required"]:
        if k not in args:
            raise ToolError(f"missing required field '{k}'")
    types = {"string": str, "integer": int, "boolean": bool}
    for k, v in args.items():
        p = sch["properties"].get(k)
        if p is None:
            raise ToolError(f"unknown field '{k}'")
        t = types[p["type"]]
        if not isinstance(v, t) or (t is int and isinstance(v, bool)):
            raise ToolError(f"field '{k}' must be {p['type']}")
        if "enum" in p and v not in p["enum"]:
            raise ToolError(f"field '{k}' must be one of {p['enum']}")


def _numbered(text, start, count):
    lines = text.splitlines()
    start = max(1, start)
    count = max(1, min(count, MAX_READ_LINES))
    chunk = lines[start - 1:start - 1 + count]
    body = "\n".join(f"{i:5d}  {l}" for i, l in enumerate(chunk, start))
    more = len(lines) - (start - 1 + len(chunk))
    tail = f"\n... {more} more lines (start_line={start + len(chunk)})" if more > 0 else ""
    return f"[{len(lines)} lines]\n{body}{tail}"


def _public(row):
    keep = ("name", "protocol", "category", "type", "license", "version", "updated",
            "zip_size", "sv_files", "sv_lines", "sva_assertions", "cover_properties",
            "covergroups", "smoke", "open_ip", "download")
    d = {k: row[k] for k in keep}
    if row["commercial"]:
        d["note"] = COMMERCIAL_NOTE
    return d


class Toolbox:
    def __init__(self, root, workspace=None, confirm=None, timeout=1800):
        self.root = os.path.realpath(root)
        self.catalog = Catalog(self.root)
        self.workspace = os.path.realpath(workspace or os.path.join(self.root, "build", "vip_agent"))
        self.vips_dir = os.path.realpath(os.environ.get("VIPS_DIR",
                                                        os.path.join(self.root, "build", "vips")))
        self.confirm = confirm or (lambda cmd: False)
        self.timeout = timeout

    # ---- dispatch -------------------------------------------------------
    def call(self, name, args):
        """Run a tool; returns (text, is_error)."""
        try:
            validate(name, args)
            return getattr(self, "t_" + name)(**args), False
        except ToolError as e:
            return f"Error: {e}", True
        except (KeyError, ValueError, OSError, re.error, zipfile.BadZipFile) as e:
            return f"Error: {type(e).__name__}: {e}", True

    def _open_row(self, name):
        row = self.catalog.find(name)
        if row is None:
            hits = self.catalog.search(name, limit=5)
            hint = ", ".join(r["name"] for r in hits) or "none"
            raise ToolError(f"no VIP named '{name}'. Closest: {hint}")
        if row["commercial"]:
            raise ToolError(f"{row['name']}: {COMMERCIAL_NOTE}")
        if not self.catalog.zip_path(row):
            raise ToolError(f"{row['zip']} not found under vips/")
        return row

    # ---- tools ----------------------------------------------------------
    def t_catalog_overview(self):
        cats = self.catalog.categories()
        total_o = sum(c["open"] for c in cats.values())
        total_c = sum(c["commercial"] for c in cats.values())
        lines = [f"{k}: {v['open']} open, {v['commercial']} commercial"
                 for k, v in sorted(cats.items())]
        return (f"{total_o} open VIPs (Apache-2.0, in vips/), {total_c} commercial "
                f"(license required, not in this repo)\n" + "\n".join(lines))

    def t_search_vips(self, query="", category=None, include_commercial=True, limit=20):
        rows = self.catalog.search(query, category, include_commercial, limit)
        if not rows:
            return "No matching VIP. Try catalog_overview or broader keywords."
        return json.dumps([_public(r) for r in rows], ensure_ascii=False, indent=1)

    def t_get_vip(self, name):
        row = self.catalog.find(name)
        if row is not None and row["commercial"]:
            return json.dumps(_public(row), ensure_ascii=False, indent=1)
        row = self._open_row(name)
        files = self.catalog.list_files(row)
        tree = "\n".join(f"  {p} ({s} B)" for p, s in files)
        try:
            readme = _numbered(self.catalog.read_file(row, "README.md"), 1, 120)
        except KeyError:
            readme = "(no README.md)"
        return (json.dumps(_public(row), ensure_ascii=False, indent=1)
                + f"\n\nFiles ({len(files)}):\n{tree}\n\nREADME.md:\n{readme}")

    def t_read_vip_file(self, name, path, start_line=1, max_lines=MAX_READ_LINES):
        row = self._open_row(name)
        try:
            text = self.catalog.read_file(row, path)
        except KeyError:
            raise ToolError(f"{path} not in {row['name']}; call get_vip for the file list")
        return _numbered(text, start_line, max_lines)

    def t_grep_vips(self, name, pattern, glob=None, max_hits=50):
        max_hits = max(1, min(max_hits, 300))
        rows = ([r for r in self.catalog.rows if not r["commercial"] and self.catalog.zip_path(r)]
                if name.strip() == "*" else [self._open_row(name)])
        out = []
        for r in rows:
            for rel, ln, text in self.catalog.grep(r, pattern, glob, max_hits - len(out)):
                out.append(f"{r['name']}/{rel}:{ln}: {text}")
            if len(out) >= max_hits:
                out.append(f"(stopped at {max_hits} hits)")
                break
        return "\n".join(out) or "No match."

    def _repo_path(self, path):
        rel = os.path.normpath(path.replace("\\", "/")).lstrip("/")
        full = os.path.realpath(os.path.join(self.root, rel))
        if not full.startswith(self.root + os.sep):
            raise ToolError("path is outside the repository")
        rel = os.path.relpath(full, self.root).replace(os.sep, "/")
        if not any(rel == p or rel.startswith(p) for p in READABLE_PREFIXES):
            raise ToolError("not readable by the agent; allowed: " + ", ".join(READABLE_PREFIXES)
                            + " (VIP sources: use read_vip_file)")
        return full

    def t_read_repo_file(self, path, start_line=1, max_lines=MAX_READ_LINES):
        full = self._repo_path(path)
        if os.path.isdir(full):
            entries = sorted(os.listdir(full))
            return "Directory listing:\n" + "\n".join(
                e + ("/" if os.path.isdir(os.path.join(full, e)) else "") for e in entries)
        with open(full, encoding="utf-8", errors="replace") as f:
            return _numbered(f.read(), start_line, max_lines)

    def _ws_path(self, path):
        rel = path.replace("\\", "/").lstrip("/")
        full = os.path.realpath(os.path.join(self.workspace, rel))
        if not full.startswith(self.workspace + os.sep):
            raise ToolError("path is outside the agent workspace")
        return full

    def t_write_workspace_file(self, path, content):
        full = self._ws_path(path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Wrote {len(content.splitlines())} lines to {os.path.relpath(full, self.root)}"

    # ---- checks ---------------------------------------------------------
    def _extract(self, row, fresh):
        dest = os.path.join(self.vips_dir, row["name"])
        if os.path.isdir(dest) and not fresh:
            return dest
        shutil.rmtree(dest, ignore_errors=True)
        os.makedirs(self.vips_dir, exist_ok=True)
        with self.catalog.open_zip(row) as zf:
            for m in zf.namelist():  # zips are ours, but refuse odd members anyway
                if m.startswith("/") or ".." in m.split("/"):
                    raise ToolError(f"unsafe member {m} in {row['zip']}")
            zf.extractall(self.vips_dir)
        return dest

    @staticmethod
    def _need(check):
        missing = []
        if check == "elab":
            try:
                import pyslang  # noqa: F401
            except ImportError:
                missing.append("pyslang (pip install pyslang==12.0.0)")
        if check in ("smoke", "func") and not shutil.which("iverilog"):
            missing.append("iverilog")
        if check in ("uvm", "uvm_smoke") and not shutil.which(os.environ.get("VERILATOR", "verilator")):
            missing.append("verilator")
        return missing

    def t_run_check(self, target, check, test=None, fresh=False):
        missing = self._need(check)
        if missing:
            raise ToolError("missing tools: " + ", ".join(missing)
                            + ". Install with: bash tools/install_tools.sh")
        env = dict(os.environ, VIPS_DIR=self.vips_dir)
        py = sys.executable or "python3"
        if target.startswith("workspace:"):
            if check != "elab":
                raise ToolError("workspace targets support check=elab only")
            d = self._ws_path(target.split(":", 1)[1] or ".")
            if not os.path.isdir(d):
                raise ToolError(f"{target} is not a directory")
            cmd, env["ELAB_STRICT"] = [py, "tools/elab_scan.py", d + "/"], "1"
        else:
            row = self._open_row(target)
            name = row["name"]
            vdir = self._extract(row, fresh)
            if check == "elab":
                cmd, env["ELAB_STRICT"] = [py, "tools/elab_scan.py", vdir + "/"], "1"
            elif check == "smoke":
                shutil.rmtree(os.path.join(self.root, "smoke", name), ignore_errors=True)
                cmd = ["bash", "smoke/run_smoke.sh", name]
            elif check == "func":
                cmd = [py, "tools/run_func_tests.py", name]
            else:
                cmd = [py, "tools/run_uvm_tests.py", name]
                if check == "uvm_smoke":
                    cmd += ["--smoke", "--strict"]
                if test:
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_,]*", test):
                        raise ToolError("test must be a UVM test class name")
                    cmd += ["--test", test]
        shown = " ".join(cmd)
        if not self.confirm(shown):
            return "Not run: the user did not approve `" + shown + "`."
        try:
            p = subprocess.run(cmd, cwd=self.root, env=env, capture_output=True, text=True,
                               timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise ToolError(f"timed out after {self.timeout}s: {shown}")
        out = (p.stdout or "") + (p.stderr or "")
        verdict = [l for l in out.splitlines() if re.match(
            r"^(ELAB_(LRM_)?ERRORS=|SMOKE_|FUNC_|UVM_(SMOKE_)?(PASS|FAIL|ERROR|WARN)|"
            r"RAL_PASS|SB_PASS|COV_PASS|TEST PASSED)", l)]
        tail = "\n".join(out.splitlines()[-TAIL_LINES:])
        return (f"$ {shown}\nexit={p.returncode}\nverdict:\n" + ("\n".join(verdict) or "(none)")
                + f"\n\nlog tail:\n{tail}")
