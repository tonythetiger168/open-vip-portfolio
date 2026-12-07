---
name: open-vip
description: Find, explain, integrate and check VIPs from this open-vip-portfolio repo (UVM/SystemVerilog verification IP zips, CSV catalog, elab/smoke/func/UVM checks). Use when asked which VIP fits a protocol, what a VIP contains, how to hook it into a testbench, or to run its checks.
---

# Open VIP agent (Claude Code skill)

This is the Claude Code front end of `tools/vip_agent.py`. Same tools, same
rules; Claude Code is the model, so no API key is needed. Run every command
from the repository root.

## Tools (deterministic, no model call)

```bash
python3 tools/vip_agent.py tool catalog_overview
python3 tools/vip_agent.py tool search_vips '{"query": "i2c"}'
python3 tools/vip_agent.py tool get_vip '{"name": "I2C-VIP"}'
python3 tools/vip_agent.py tool read_vip_file '{"name": "I2C-VIP", "path": "i2c/i2c_driver.svh"}'
python3 tools/vip_agent.py tool grep_vips '{"name": "*", "pattern": "extends uvm_env", "glob": "*.sv*"}'
python3 tools/vip_agent.py tool read_repo_file '{"path": "docs/UVM_SMOKE.md"}'
python3 tools/vip_agent.py tool write_workspace_file '{"path": "my_tb/tb_top.sv", "content": "..."}'
python3 tools/vip_agent.py --yes tool run_check '{"target": "I2C-VIP", "check": "elab"}'
```

`run_check` checks: `elab` (pyslang strict; also `workspace:<subdir>`),
`smoke` (iverilog), `func`, `uvm`, `uvm_smoke` (Verilator). Ask the person
before running `uvm`/`uvm_smoke` (minutes per VIP). Missing tools: tell them
to run `bash tools/install_tools.sh`.

## Rules

1. Ground every statement about a VIP in its sources (`get_vip`,
   `read_vip_file`, `grep_vips`) and cite `<VIP>/<path>:<line>`.
2. Only Apache-2.0 VIPs are in this repo. For a catalog row marked
   `Commercial (license required)`, give its public metadata and point to
   README.md "Commercial VIPs"; never guess or write its contents.
3. Write generated testbench or env code under `build/vip_agent/` (the
   workspace), reuse the VIP's own classes and interfaces, and check it with
   `run_check` `elab` on `workspace:<subdir>`.
4. Do not edit `vips/*.zip`; VIP changes go through `build/vips/<VIP>/` and
   `tools/pack_vips.sh <VIP>`.
5. Answer in the person's language (English, 中文, or mixed).
