# Copyright 2026 VIP Portfolio Contributors
# SPDX-License-Identifier: Apache-2.0
"""Read-only view of vip_individual_portfolio.csv and the vips/*.zip archives.

Only the open (Apache-2.0) VIPs ship in this repository. Commercial rows of the
catalog are listed with their public metadata only: their sources are not here
and the agent must never try to reconstruct them.
"""
import csv
import fnmatch
import os
import re
import zipfile

CSV_NAME = "vip_individual_portfolio.csv"
COMMERCIAL_NOTE = ("Commercial VIP (license required): its sources are not in this "
                   "repository. See README.md#commercial-vips-license-required.")

# CSV column -> agent field
_FIELDS = {
    "類別": "category", "Protocol": "protocol", "類型": "type", "VIP檔案": "zip",
    "大小(zip)": "zip_size", "SV檔案數": "sv_files", "SV行數": "sv_lines",
    "SVA assertions": "sva_assertions", "cover property": "cover_properties",
    "covergroups": "covergroups", "版本": "version", "最後更新": "updated",
    "Smoke測試(L1b)": "smoke", "下載路徑": "download", "License": "license",
    "open-ip 對應": "open_ip",
}


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", s.lower())


class Catalog:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.vips_dir = os.path.join(self.root, "vips")
        self.rows = []
        with open(os.path.join(self.root, CSV_NAME), encoding="utf-8-sig", newline="") as f:
            for raw in csv.DictReader(f):
                row = {v: (raw.get(k) or "").strip() for k, v in _FIELDS.items()}
                row["name"] = row["zip"][:-4] if row["zip"].endswith(".zip") else row["zip"]
                row["commercial"] = not row["license"].lower().startswith("apache")
                self.rows.append(row)
        self._by_key = {}
        for r in self.rows:
            for key in (r["name"], r["zip"]):
                self._by_key.setdefault(key.lower(), r)

    # ---- lookup -------------------------------------------------------
    def find(self, name):
        """Exact VIP lookup by name ('UART-VIP'), zip name or protocol."""
        if not name:
            return None
        n = name.strip()
        r = self._by_key.get(n.lower())
        if r:
            return r
        nn = _norm(n)
        exact = [r for r in self.rows
                 if nn in (_norm(r["name"]), _norm(r["protocol"]),
                           _norm(r["name"].replace("-UVM-VIP", "").replace("-VIP", "")))]
        return exact[0] if len(exact) == 1 else None

    def search(self, query="", category=None, include_commercial=True, limit=20):
        tokens = [_norm(t) for t in re.split(r"[\s,/;]+", query or "") if _norm(t)]
        if any(len(t) > 1 for t in tokens):
            tokens = [t for t in tokens if len(t) > 1]
        out = []
        for r in self.rows:
            if not include_commercial and r["commercial"]:
                continue
            if category and _norm(category) not in _norm(r["category"]):
                continue
            score = 0
            for t in tokens:
                best = 0
                for field, w in (("name", 3), ("protocol", 3), ("open_ip", 1), ("category", 1)):
                    words = [_norm(x) for x in re.split(r"[^A-Za-z0-9]+", r[field]) if x]
                    if t in words or t == _norm(r[field]):
                        best = max(best, 4 * w)
                    elif any(x.startswith(t) for x in words):
                        best = max(best, 2 * w)
                    elif len(t) >= 4 and t in _norm(r[field]):
                        best = max(best, w)
                score += best + (100 if best else 0)  # more matched keywords first
            if tokens and score == 0:
                continue
            out.append((score, r))
        out.sort(key=lambda x: (-x[0], x[1]["commercial"], x[1]["name"]))
        return [r for _, r in out[:max(1, limit)]]

    def categories(self):
        cats = {}
        for r in self.rows:
            c = cats.setdefault(r["category"], {"open": 0, "commercial": 0})
            c["commercial" if r["commercial"] else "open"] += 1
        return cats

    # ---- zip access ---------------------------------------------------
    def zip_path(self, row):
        p = os.path.join(self.vips_dir, row["zip"])
        return p if os.path.isfile(p) else None

    def open_zip(self, row):
        p = self.zip_path(row)
        return zipfile.ZipFile(p) if p else None

    @staticmethod
    def _inner(zf, path):
        """Map a path given relative to the VIP root to the zip member name."""
        names = zf.namelist()
        top = names[0].split("/")[0] if names else ""
        p = path.replace("\\", "/").lstrip("/")
        if ".." in p.split("/"):
            raise ValueError("path must not contain '..'")
        for cand in (p, f"{top}/{p}"):
            if cand in names:
                return cand
        raise KeyError(path)

    def list_files(self, row):
        with self.open_zip(row) as zf:
            top = zf.namelist()[0].split("/")[0]
            return [(i.filename[len(top) + 1:], i.file_size)
                    for i in zf.infolist() if not i.is_dir()]

    def read_file(self, row, path):
        with self.open_zip(row) as zf:
            return zf.read(self._inner(zf, path)).decode("utf-8", errors="replace")

    def grep(self, row, pattern, glob=None, max_hits=50):
        rx = re.compile(pattern)
        hits = []
        with self.open_zip(row) as zf:
            top = zf.namelist()[0].split("/")[0]
            for info in zf.infolist():
                if info.is_dir():
                    continue
                rel = info.filename[len(top) + 1:]
                if glob and not fnmatch.fnmatch(rel, glob):
                    continue
                text = zf.read(info).decode("utf-8", errors="replace")
                for i, line in enumerate(text.splitlines(), 1):
                    if rx.search(line):
                        hits.append((rel, i, line.strip()[:200]))
                        if len(hits) >= max_hits:
                            return hits
        return hits
