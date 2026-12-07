#!/usr/bin/env python3
# Copyright 2026 VIP Portfolio Contributors
# SPDX-License-Identifier: Apache-2.0
"""vip_agent.py -- Open VIP agent: ask Claude about, integrate and check the open VIPs.

  python3 tools/vip_agent.py                       interactive chat
  python3 tools/vip_agent.py ask "I need an I2C VIP; how do I hook it up?"
  python3 tools/vip_agent.py tool search_vips '{"query": "axi"}'   (no model call)
  python3 tools/vip_agent.py tools                 list the agent's tools

Options: --model (default claude-opus-5-5), --effort low|medium|high|xhigh|max,
--yes (approve every run_check without asking), --workspace DIR (default
build/vip_agent), --no-fallbacks. Credentials: `ant auth login` or ANTHROPIC_API_KEY.
See docs/VIP_AGENT.md.
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from vipagent.toolbox import TOOL_DEFS, Toolbox  # noqa: E402


def make_confirm(auto_yes):
    def confirm(cmd):
        if auto_yes:
            sys.stderr.write(f"  [run] {cmd}\n")
            return True
        if not sys.stdin.isatty():
            sys.stderr.write(f"  [skipped, no terminal to approve; use --yes] {cmd}\n")
            return False
        ans = input(f"\n  Run `{cmd}`? [y/N] ").strip().lower()
        return ans in ("y", "yes")
    return confirm


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default=os.environ.get("VIP_AGENT_MODEL", "claude-opus-5-5"))
    ap.add_argument("--effort", default="high",
                    choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--yes", action="store_true", help="approve every check run")
    ap.add_argument("--workspace", help="where generated files go (default build/vip_agent)")
    ap.add_argument("--no-fallbacks", action="store_true",
                    help="do not send the server-side refusal fallback beta")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("chat", help="interactive chat (default)")
    a = sub.add_parser("ask", help="one question, then exit")
    a.add_argument("question", nargs="+")
    t = sub.add_parser("tool", help="call one tool directly, without the model")
    t.add_argument("name")
    t.add_argument("args", nargs="?", default="{}", help="JSON object")
    sub.add_parser("tools", help="list tools")
    ns = ap.parse_args(argv)

    box = Toolbox(ROOT, ns.workspace, make_confirm(ns.yes))
    if ns.cmd == "tools":
        for d in TOOL_DEFS:
            print(f"{d['name']}: {d['description']}")
        return 0
    if ns.cmd == "tool":
        try:
            args = json.loads(ns.args)
        except json.JSONDecodeError as e:
            print(f"Error: args is not JSON: {e}", file=sys.stderr)
            return 2
        text, err = box.call(ns.name, args)
        print(text)
        return 1 if err else 0

    try:
        import anthropic
    except ImportError:
        print("Install the Anthropic SDK first: pip install -r tools/vipagent/requirements.txt",
              file=sys.stderr)
        return 2
    from vipagent.agent import Agent
    agent = Agent(box, anthropic.Anthropic(), model=ns.model, effort=ns.effort,
                  fallbacks=not ns.no_fallbacks)

    def run(q):
        try:
            agent.ask(q)
        except anthropic.AuthenticationError:
            print("\nNo valid credentials: run `ant auth login` or set ANTHROPIC_API_KEY.",
                  file=sys.stderr)
            return False
        except anthropic.RateLimitError:
            print("\nRate limited after retries; try again later.", file=sys.stderr)
        except anthropic.APIStatusError as e:
            print(f"\nAPI error {e.status_code}: {e.message}", file=sys.stderr)
        except anthropic.APIConnectionError:
            print("\nNetwork error reaching the Claude API.", file=sys.stderr)
        return True

    if ns.cmd == "ask":
        return 0 if run(" ".join(ns.question)) else 1
    print(f"Open VIP agent ({ns.model}). Ask about the open VIPs; Ctrl-D or 'exit' to quit.")
    while True:
        try:
            q = input("\nvip> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if q in ("exit", "quit"):
            break
        if q and not run(q):
            return 1
    u = agent.usage
    print(f"tokens: in {u['input']}, out {u['output']}, cache read {u['cache_read']}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
