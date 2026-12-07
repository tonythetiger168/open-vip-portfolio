# Copyright 2026 VIP Portfolio Contributors
# SPDX-License-Identifier: Apache-2.0
"""Offline tests for the Open VIP agent (no API key, no EDA tools needed).

  python3 -m unittest discover -s tools/vipagent/tests -t tools
"""
import io
import json
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace as NS

from vipagent.agent import Agent
from vipagent.toolbox import TOOL_DEFS, Toolbox, ToolError, validate

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


class ToolboxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ws = tempfile.mkdtemp()
        cls.box = Toolbox(ROOT, cls.ws)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.ws, ignore_errors=True)

    def test_catalog_counts_match_zips(self):
        open_rows = [r for r in self.box.catalog.rows if not r["commercial"]]
        zips = {f for f in os.listdir(os.path.join(ROOT, "vips")) if f.endswith(".zip")}
        self.assertEqual({r["zip"] for r in open_rows}, zips)

    def test_search_ranks_exact_protocol_first(self):
        out = json.loads(self.box.call("search_vips", {"query": "i2c"})[0])
        self.assertEqual(out[0]["name"], "I2C-VIP")
        out = json.loads(self.box.call("search_vips", {"query": "axi stream"})[0])
        self.assertEqual(out[0]["name"], "AXI_Stream-UVM-VIP")

    def test_get_and_read_open_vip(self):
        text, err = self.box.call("get_vip", {"name": "uart"})
        self.assertFalse(err, text)
        self.assertIn("UART-VIP", text)
        name = "UART-VIP"
        row = self.box.catalog.find(name)
        path = next(p for p, _ in self.box.catalog.list_files(row) if p.endswith(".sv"))
        text, err = self.box.call("read_vip_file", {"name": name, "path": path, "max_lines": 5})
        self.assertFalse(err, text)
        self.assertRegex(text, r"^\[\d+ lines\]\n\s+1  ")

    def test_grep_all(self):
        text, err = self.box.call("grep_vips", {"name": "*", "pattern": r"extends\s+uvm_env",
                                                "max_hits": 5})
        self.assertFalse(err)
        self.assertEqual(len([l for l in text.splitlines() if "uvm_env" in l]), 5)

    def test_commercial_is_metadata_only(self):
        row = next(r for r in self.box.catalog.rows if r["commercial"])
        text, err = self.box.call("get_vip", {"name": row["name"]})
        self.assertFalse(err)
        self.assertIn("license required", text)
        self.assertNotIn("Files (", text)
        for tool, args in (("read_vip_file", {"name": row["name"], "path": "README.md"}),
                           ("grep_vips", {"name": row["name"], "pattern": "x"}),
                           ("run_check", {"target": row["name"], "check": "elab"})):
            text, err = self.box.call(tool, args)
            self.assertTrue(err, tool)

    def test_repo_reads_are_sandboxed(self):
        self.assertFalse(self.box.call("read_repo_file", {"path": "docs/UVM_SMOKE.md",
                                                          "max_lines": 3})[1])
        for bad in ("../etc/passwd", "/etc/passwd", "docs/../../x", ".git/config",
                    "vips/UART-VIP.zip"):
            text, err = self.box.call("read_repo_file", {"path": bad})
            self.assertTrue(err, bad)

    def test_workspace_writes_are_sandboxed(self):
        text, err = self.box.call("write_workspace_file", {"path": "t/a.sv", "content": "x\n"})
        self.assertFalse(err, text)
        self.assertTrue(os.path.isfile(os.path.join(self.ws, "t", "a.sv")))
        for bad in ("../evil.sv", "/tmp/../../evil.sv", "t/../../evil.sv"):
            self.assertTrue(self.box.call("write_workspace_file",
                                          {"path": bad, "content": ""})[1], bad)

    def test_run_check_needs_approval(self):
        box = Toolbox(ROOT, self.ws, confirm=lambda cmd: False)
        box._need = lambda check: []
        os.makedirs(os.path.join(self.ws, "w"), exist_ok=True)
        text, err = box.call("run_check", {"target": "workspace:w", "check": "elab"})
        self.assertFalse(err)
        self.assertIn("Not run", text)
        self.assertTrue(box.call("run_check", {"target": "workspace:w", "check": "smoke"})[1])

    def test_validate(self):
        validate("get_vip", {"name": "x"})
        for name, args in (("get_vip", {}), ("get_vip", {"name": 3}),
                           ("run_check", {"target": "x", "check": "rm"}),
                           ("search_vips", {"limit": True}), ("nope", {})):
            with self.assertRaises(ToolError):
                validate(name, args)

    def test_tool_schemas_are_strict_objects(self):
        for t in TOOL_DEFS:
            s = t["input_schema"]
            self.assertEqual(s["type"], "object")
            self.assertFalse(s["additionalProperties"])
            self.assertTrue(set(s["required"]) <= set(s["properties"]))


# ---- agent loop with a scripted fake client ----------------------------------
class _Stream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        for b in self.msg.content:
            if b.type == "text":
                yield NS(type="content_block_delta", delta=NS(type="text_delta", text=b.text))

    def get_final_message(self):
        return self.msg


class _FakeClient:
    def __init__(self, turns):
        self.turns, self.requests = list(turns), []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append({**kw, "messages": list(kw["messages"])})
        return _Stream(self.turns.pop(0))


def _msg(stop, *blocks):
    return NS(stop_reason=stop, content=list(blocks),
              usage=NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=0))


class AgentLoopTest(unittest.TestCase):
    def test_tool_round_trip(self):
        client = _FakeClient([
            _msg("tool_use", NS(type="thinking", thinking="", signature="s"),
                 NS(type="tool_use", id="t1", name="search_vips", input={"query": "i2c"}),
                 NS(type="tool_use", id="t2", name="get_vip", input={}),),
            _msg("end_turn", NS(type="text", text="Use I2C-VIP.")),
        ])
        out = io.StringIO()
        agent = Agent(Toolbox(ROOT, tempfile.mkdtemp()), client, out=out, log=io.StringIO())
        self.assertEqual(agent.ask("which VIP for i2c?"), "Use I2C-VIP.")
        req = client.requests[1]
        self.assertEqual(req["model"], "claude-opus-5-5")
        self.assertEqual(req["fallbacks"], "default")
        self.assertEqual(req["thinking"], {"type": "adaptive"})
        # assistant turn sent back unchanged (thinking kept), both results in one message
        self.assertEqual(req["messages"][1]["role"], "assistant")
        self.assertEqual(req["messages"][1]["content"][0].type, "thinking")
        results = req["messages"][2]["content"]
        self.assertEqual([r["tool_use_id"] for r in results], ["t1", "t2"])
        self.assertIn("I2C-VIP", results[0]["content"])
        self.assertFalse(results[0]["is_error"])
        self.assertTrue(results[1]["is_error"])
        self.assertIn("Use I2C-VIP.", out.getvalue())

    def test_refusal_and_truncation(self):
        client = _FakeClient([
            _msg("max_tokens", NS(type="tool_use", id="t1", name="write_workspace_file",
                                  input={"path": "a.sv"})),
            _msg("refusal"),
        ])
        out = io.StringIO()
        agent = Agent(Toolbox(ROOT, tempfile.mkdtemp()), client, fallbacks=False,
                      out=out, log=io.StringIO())
        self.assertEqual(agent.ask("x"), "")
        self.assertNotIn("fallbacks", client.requests[0])
        res = client.requests[1]["messages"][2]["content"][0]
        self.assertTrue(res["is_error"])
        self.assertIn("max_tokens", res["content"])
        self.assertIn("declined", out.getvalue())


if __name__ == "__main__":
    unittest.main()
