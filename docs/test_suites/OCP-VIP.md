# OCP-IP Open Core Protocol 測試套件（OCP-VIP）

> 由 `tools/gen_test_suite_docs.py` 依 VIP 內容、`func_report.csv` 與 `mutation_report.csv` 自動產生，請勿手動修改。

## 1. 概要

| 項目 | 內容 |
|---|---|
| 類別 | Interconnect |
| 類型 | UVM VIP |
| 功能測試 | 1 個檔案，36 個 check，全部通過 |
| Mutation | 28/28 個 mutant 被偵測（100%） |
| 判定 | **✅ Sufficient**（36 個 check，mutation score 100%） |

## 2. 可執行的功能測試

執行：`python3 tools/run_func_tests.py OCP-VIP`（Icarus Verilog 或 Verilator 5.054）。

### `tb/smoke_func_tb.sv`

結果：**PASS**（iverilog，36 checks）

模型合約與範圍（摘自測試檔頭）：

```text
Functional smoke testbench (OCP DUT model)
```

| # | Check | 類型 |
|---|---|---|
| 1 | idle in reset | check |
| 2 | posted WR / BCST have no response (%0d) | check |
| 3 | reset value 0 | check |
| 4 | WRNP: DVA with no data | check |
| 5 | WRNP / WR / BCST data, byte enables 0101 | check |
| 6 | WRNP burst: one response per beat, SRespLast on the last | check |
| 7 | INCR read burst | check |
| 8 | WRAP 4 from 0x108 wraps at 0x110 | check |
| 9 | WRAP 2 write from 0x204 | check |
| 10 | STRM: one address, last write wins | check |
| 11 | 16-beat bursts | check |
| 12 | misaligned / out of range: ERR | check |
| 13 | burst off the end: ERR on the beat outside | check |
| 14 | length 0, XOR: ERR | check |
| 15 | WRAP 3: ERR on every beat | check |
| 16 | only the beat inside was written | check |
| 17 | wrong address: ERR on that beat only | check |
| 18 | MCmd changed in a burst: ERR | check |
| 19 | MBurstLength changed: ERR | check |
| 20 | MReqLast early / missing: ERR | check |
| 21 | ERR beats wrote nothing; the next beat on 0x48 did | check |
| 22 | RDEX then WR to the word; RDEX then RD: ERR, then unlocked | check |
| 23 | RDEX then a write elsewhere / RDEX burst: ERR | check |
| 24 | the write after RDEX to another word did not happen | check |
| 25 | RDL + WRC: DVA, a second WRC: FAIL | check |
| 26 | write to the reserved word clears the reservation | check |
| 27 | write to another word keeps the reservation | check |
| 28 | WRC elsewhere: FAIL and cleared | check |
| 29 | RDL burst ERR; RDL + WRC DVA | check |
| 30 | only the successful WRCs wrote | check |
| 31 | queue full: SCmdAccept low, responses held | check |
| 32 | held responses stable (%0d clocks) | check |
| 33 | 16 responses in order under MRespAccept back-pressure | check |
| 34 | golden: SCmdAccept wait states %0d | check |
| 35 | reset | check |
| 36 | after reset: no reservation, memory 0 | check |

## 3. UVM 測試平台內容

UVM agent test（`ocp_func_test`：directed + constrained-random 流量，scoreboard 以 DUT 模型的參考模型逐筆比對，並比對 driver 與 monitor 的 transaction）在 Verilator 上以 `python3 tools/run_uvm_tests.py OCP-VIP` 執行；agent 由 `tools/gen_uvm_agents.py` 依 `tools/uvm_agents/` 的協定 spec 產生。

| 項目 | 數量 | 名稱 |
|---|---|---|
| UVM tests | 3 | `ocp_base_test`, `ocp_func_test`, `ocp_ral_test` |
| Sequences | 3 | `ocp_base_sequence`, `ocp_directed_sequence`, `ocp_transaction` |
| SVA（assert / cover property） | 7 / 5 | - |
| Covergroups / coverpoints | 1 / 6 | |

## 4. 充分度判定與缺口

判定：**✅ Sufficient**（36 個 check，mutation score 100%）。

無已知缺口。

