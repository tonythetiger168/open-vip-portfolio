# CXS CCIX Stream Interface 測試套件（CXS-VIP）

> 由 `tools/gen_test_suite_docs.py` 依 VIP 內容、`func_report.csv` 與 `mutation_report.csv` 自動產生，請勿手動修改。

## 1. 概要

| 項目 | 內容 |
|---|---|
| 類別 | Interconnect |
| 類型 | UVM VIP |
| 功能測試 | 1 個檔案，49 個 check，全部通過 |
| Mutation | 28/28 個 mutant 被偵測（100%） |
| 判定 | **✅ Sufficient**（49 個 check，mutation score 100%） |

## 2. 可執行的功能測試

執行：`python3 tools/run_func_tests.py CXS-VIP`（Icarus Verilog 或 Verilator 5.054）。

### `tb/smoke_func_tb.sv`

結果：**PASS**（iverilog，49 checks）

模型合約與範圍（摘自測試檔頭）：

```text
Functional smoke testbench (CXS DUT model)
```

| # | Check | 類型 |
|---|---|---|
| 1 | idle in reset | check |
| 2 | STOP: no CXSACTIVEACK, no credits | check |
| 3 | CXSACTIVEACK %0d clocks after CXSACTIVEREQ | check |
| 4 | no credit before RUN | check |
| 5 | 8 credits granted, no more (%0d) | check |
| 6 | five words out (%0d) | check |
| 7 | START0 + END0 in slot 0: one word, slot 1 ignored | check |
| 8 | END0PTR = 1: two-word packet | check |
| 9 | START1 / END1: two packets in a flit | check |
| 10 | four-word packet over three flits | check |
| 11 | packet starting in the slot after an END | check |
| 12 | no error so far | check |
| 13 | END0ERR on a one-slot packet | check |
| 14 | END1ERR: only the second packet | check |
| 15 | END0ERR: only the first packet | check |
| 16 | END0ERR with END0PTR = 1 | check |
| 17 | END errors are not receiver errors | check |
| 18 | aborts: nine entries (%0d) | check |
| 19 | START in slot 0 of an open packet: marker before the new packet | check |
| 20 | START in slot 1: slot 0 still belongs to the open packet | check |
| 21 | ABORT reported for each | check |
| 22 | orphan ENDs reported, nothing output | check |
| 23 | 16-word packet passes whole | check |
| 24 | 17-word packet: 16 words and a marker (%0d) | check |
| 25 | LONG reported once | check |
| 26 | words after the cut dropped, START after the cut is not an abort | check |
| 27 | malformed flits dropped | check |
| 28 | CNTL reported for each (%0d) | check |
| 29 | CXSLAST: only the flit that leaves a packet open | check |
| 30 | flit without a credit: NOCRD, dropped | check |
| 31 | credit return underflow: RTN | check |
| 32 | CXSDEACTHINT after 24 idle clocks (%0d) | check |
| 33 | a flit clears CXSDEACTHINT | check |
| 34 | credits back to 8 | check |
| 35 | CXSACTIVEACK held while credits are out | check |
| 36 | seven credits returned (%0d) | check |
| 37 | STOP after the last return | check |
| 38 | flit in DEACTIVATE accepted | check |
| 39 | no credit in STOP | check |
| 40 | flit in STOP: STATE + NOCRD | check |
| 41 | credit return in STOP: STATE + RTN | check |
| 42 | flit in ACTIVATE: STATE + NOCRD | check |
| 43 | RUN again | check |
| 44 | 80 words in order, none lost | check |
| 45 | credit wait states %0d, max held %0d | check |
| 46 | golden: ACTIVATE clocks %0d, waits %0d, grants %0d | check |
| 47 | reset clears the receiver | check |
| 48 | credits again after reset | check |
| 49 | reset closed the open packet | check |

## 3. UVM 測試平台內容

UVM agent test（`cxs_func_test`：directed + constrained-random 流量，scoreboard 以 DUT 模型的參考模型逐筆比對，並比對 driver 與 monitor 的 transaction）在 Verilator 上以 `python3 tools/run_uvm_tests.py CXS-VIP` 執行；agent 由 `tools/gen_uvm_agents.py` 依 `tools/uvm_agents/` 的協定 spec 產生。

| 項目 | 數量 | 名稱 |
|---|---|---|
| UVM tests | 2 | `cxs_base_test`, `cxs_func_test` |
| Sequences | 3 | `cxs_base_sequence`, `cxs_directed_sequence`, `cxs_transaction` |
| SVA（assert / cover property） | 11 / 5 | - |
| Covergroups / coverpoints | 1 / 15 | |

## 4. 充分度判定與缺口

判定：**✅ Sufficient**（49 個 check，mutation score 100%）。

無已知缺口。

