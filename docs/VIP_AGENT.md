# Open VIP agent（Open VIP 智能體）

An AI assistant for this portfolio, built on the Claude API. It finds the
right VIP for a protocol, explains what is inside a VIP from its real sources,
writes integration code (testbench top, env hookup, sequences) into a scratch
workspace, and runs the repository's own open-source checks and explains the
results.

一個以 Claude API 打造的 VIP 助手：依協定找 VIP、根據原始碼解說 VIP 內容、
產生整合用的 testbench／env 程式碼，並執行本 repo 的開源檢查（elab、smoke、
功能測試、Verilator UVM）再解讀結果。

## Two ways to use it

| | Command line agent | Claude Code skill |
|---|---|---|
| Entry | `python3 tools/vip_agent.py` | `.claude/skills/open-vip/SKILL.md` |
| Model | Claude API (`claude-opus-5-5` by default) | the Claude Code session itself |
| Needs | `pip install -r tools/vipagent/requirements.txt` and credentials | Claude Code opened in this repo |

Both use the same tool layer (`tools/vipagent/toolbox.py`), so the rules
below hold for both.

## Quick start (command line)

```bash
pip install -r tools/vipagent/requirements.txt
ant auth login            # or: export ANTHROPIC_API_KEY=...

python3 tools/vip_agent.py                                   # chat
python3 tools/vip_agent.py ask "我要驗 I2C controller，哪個 VIP 適合？怎麼接？"
python3 tools/vip_agent.py ask "Write a tb_top that instantiates the APB VIP against my apb_slave (paddr 12 bits)"
python3 tools/vip_agent.py --yes ask "Run the elab and func checks on CAN_FD-UVM-VIP and explain any failure"
```

Options: `--model` (or `VIP_AGENT_MODEL`), `--effort low|medium|high|xhigh|max`
(default `high`), `--yes` (approve every check run), `--workspace DIR`
(default `build/vip_agent/`), `--no-fallbacks`.

The tools also run without any model, which is handy for scripts:

```bash
python3 tools/vip_agent.py tools
python3 tools/vip_agent.py tool search_vips '{"query": "axi stream"}'
python3 tools/vip_agent.py tool get_vip '{"name": "UART-VIP"}'
```

## Tools

| Tool | What it does |
|---|---|
| `catalog_overview` | open and commercial VIP counts per category |
| `search_vips` | keyword search over `vip_individual_portfolio.csv` |
| `get_vip` | metadata, file tree and README of one VIP (read straight from its zip) |
| `read_vip_file` | numbered lines of a file inside a VIP zip |
| `grep_vips` | regex search in one VIP or all open VIPs (`"*"`) |
| `read_repo_file` | README, `docs/`, `tools/`, smoke harness, CI files |
| `write_workspace_file` | write generated code under the workspace only |
| `run_check` | `elab`, `smoke`, `func`, `uvm`, `uvm_smoke` on a VIP; `elab` on `workspace:<subdir>` |

`run_check` extracts the VIP zip to `build/vips/<VIP>` (or `$VIPS_DIR`) when
it is not there yet (`fresh: true` re-extracts) and runs the same command CI
runs. It needs the toolchain from `bash tools/install_tools.sh`; when a tool
is missing it says so instead of running. A `smoke` run updates the VIP's row
in `smoke/smoke_report.csv`, as a manual run would.

## Safety rules (enforced in code)

- Reads stay inside this repository; VIP sources are read from `vips/*.zip`.
- Writes go only under the workspace.
- Commands are fixed templates of the repo's scripts, never free shell, and
  each one asks for approval (`--yes` approves all; with no terminal and no
  `--yes`, runs are skipped).
- Commercial catalog rows expose public metadata only: their sources are not
  in this repository and the agent says they need a license.

## How it works

`tools/vipagent/agent.py` is a manual agent loop on the Messages API: it
streams each turn, runs the tools Claude asks for, and sends all results
back in one message. Each assistant turn is sent back unchanged (thinking
included). Requests use adaptive thinking, the `effort` you choose, prompt
caching, and the server-side refusal fallback (`fallbacks: "default"`; turn
it off with `--no-fallbacks`). The CLI prints token usage when a chat ends.

## Tests

```bash
python3 -m unittest discover -s tools/vipagent/tests -t tools -v
```

The tests need no API key and no EDA tools (the model is replaced by a
scripted fake). CI runs them in the `vip-agent` job.
