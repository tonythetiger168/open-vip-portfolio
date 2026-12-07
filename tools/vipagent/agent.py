# Copyright 2026 VIP Portfolio Contributors
# SPDX-License-Identifier: Apache-2.0
"""Agent loop on the Claude Messages API (manual loop, streamed, client tools).

The loop is append-only: every assistant turn is sent back exactly as received
(thinking blocks included) and tool results follow in one user message.
"""
import json
import sys

from .toolbox import TOOL_DEFS, Toolbox, ToolError, validate

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """\
You are the Open VIP agent, an assistant for verification engineers using the
open-vip-portfolio repository: Apache-2.0 SystemVerilog/UVM verification IP
(VIP), one zip per protocol under vips/, a CSV catalog, and open-source checks
(pyslang elaboration, Icarus Verilog DUT smoke, self-checking functional
tests, Verilator UVM tests).

What you help with:
- Finding the right VIP for a protocol or SoC interface, comparing VIPs, and
  explaining what a VIP contains (agent, driver, monitor, sequences,
  scoreboard, coverage, SVA checkers, RAL) from its real sources.
- Integrating a VIP: how to hook its interface and env into the user's
  testbench, which files to compile and in what order, which tests to start
  from. Write generated testbench or env code to the workspace with
  write_workspace_file, and check it with run_check(check="elab",
  target="workspace:<subdir>") when the user wants it checked.
- Running the repository's checks on a VIP and explaining failures.

How to work:
- Ground every claim about a VIP in its files: use get_vip, read_vip_file and
  grep_vips before describing classes, signals, parameters or tests. Cite
  paths as <VIP>/<path>:<line>. If something is not in the sources, say so.
- Reuse the VIP's own classes, interfaces and naming in generated code; do not
  invent APIs. Keep generated code SystemVerilog-2017/UVM-1.2 compatible and
  Verilator-friendly (the repo's notes in docs/ describe known limits).
- Only open (Apache-2.0) VIPs are in this repository. Catalog rows marked
  commercial have public metadata only: say that they need a license (see
  README.md, "Commercial VIPs") and never guess or write their contents.
- run_check runs real tools and may take minutes; the user approves each run.
  If a tool is missing, tell the user how to install it
  (bash tools/install_tools.sh) instead of retrying.
- Answer in the user's language (English, 中文, or mixed). Be concise: lead
  with the answer, then the evidence.
"""


def _render_args(args):
    s = json.dumps(args, ensure_ascii=False)
    return s if len(s) < 160 else s[:157] + "..."


class Agent:
    def __init__(self, toolbox: Toolbox, client=None, model=DEFAULT_MODEL, effort="high",
                 fallbacks=True, max_tool_rounds=40, out=sys.stdout, log=sys.stderr):
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        self.client, self.toolbox, self.model = client, toolbox, model
        self.effort, self.fallbacks = effort, fallbacks
        self.max_tool_rounds = max_tool_rounds
        self.out, self.log = out, log
        self.messages = []
        self.usage = {"input": 0, "output": 0, "cache_read": 0}

    def _request(self):
        kw = dict(model=self.model, max_tokens=64000, system=SYSTEM_PROMPT,
                  tools=TOOL_DEFS, messages=self.messages,
                  thinking={"type": "adaptive"},
                  output_config={"effort": self.effort},
                  cache_control={"type": "ephemeral"})
        if self.fallbacks:
            kw.update(betas=[FALLBACK_BETA], fallbacks="default")
        return kw

    def _stream_turn(self):
        with self.client.beta.messages.stream(**self._request()) as stream:
            for event in stream:
                if (event.type == "content_block_delta"
                        and getattr(event.delta, "type", "") == "text_delta"):
                    self.out.write(event.delta.text)
                    self.out.flush()
            msg = stream.get_final_message()
        u = msg.usage
        self.usage["input"] += u.input_tokens or 0
        self.usage["output"] += u.output_tokens or 0
        self.usage["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        return msg

    def ask(self, text):
        """Send one user message and run tools until Claude answers. Returns the final text."""
        self.messages.append({"role": "user", "content": text})
        for _ in range(self.max_tool_rounds):
            try:
                msg = self._stream_turn()
            except ValueError as e:  # partial tool JSON the SDK could not parse at all
                self.log.write(f"\n[stream error: {e}; retrying]\n")
                continue
            self.messages.append({"role": "assistant", "content": msg.content})
            if msg.stop_reason == "refusal":
                self.out.write("\n[The model declined this request.]\n")
                return ""
            uses = [b for b in msg.content if b.type == "tool_use"]
            if not uses:
                self.out.write("\n")
                return "".join(b.text for b in msg.content if b.type == "text")
            results = []
            for b in uses:
                if msg.stop_reason == "max_tokens":
                    text, err = ("Error: output hit max_tokens while writing this call; "
                                 "retry with smaller input (e.g. split the file)."), True
                else:
                    try:
                        validate(b.name, b.input)
                        self.log.write(f"\n  -> {b.name} {_render_args(b.input)}\n")
                        text, err = self.toolbox.call(b.name, b.input)
                    except ToolError as e:
                        text, err = f"Error: invalid input: {e}", True
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": text, "is_error": err})
            self.messages.append({"role": "user", "content": results})
        self.out.write(f"\n[stopped after {self.max_tool_rounds} tool rounds]\n")
        return ""
