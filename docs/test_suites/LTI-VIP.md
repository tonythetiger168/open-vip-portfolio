# ARM Local Translation Interface 測試套件（LTI-VIP）

> 由 `tools/gen_test_suite_docs.py` 依 VIP 內容、`func_report.csv` 與 `mutation_report.csv` 自動產生，請勿手動修改。

## 1. 概要

| 項目 | 內容 |
|---|---|
| 類別 | Interconnect |
| 類型 | UVM VIP |
| 功能測試 | 1 個檔案，35 個 check，全部通過 |
| Mutation | 28/28 個 mutant 被偵測（100%） |
| 判定 | **✅ Sufficient**（35 個 check，mutation score 100%） |

## 2. 可執行的功能測試

執行：`python3 tools/run_func_tests.py LTI-VIP`（Icarus Verilog 或 Verilator 5.054）。

### `tb/smoke_func_tb.sv`

結果：**PASS**（iverilog，35 checks）

模型合約與範圍（摘自測試檔頭）：

```text
Functional smoke testbench (LTI DUT model)
```

| # | Check | 類型 |
|---|---|---|
| 1 | idle in reset | check |
| 2 | page 0: VA[11:0] kept, PPN from the table | check |
| 3 | TLB miss %0d clocks, hit %0d | check |
| 4 | read-only page: write PERMFAULT, read OKAY | check |
| 5 | secure page: non-secure PERMFAULT, secure OKAY | check |
| 6 | invalid page: TRANSFAULT | check |
| 7 | VA above the table: TRANSFAULT | check |
| 8 | page 63 | check |
| 9 | pages 10 and 11 | check |
| 10 | fault latency %0d | check |
| 11 | no protocol error so far | check |
| 12 | ID of a fault reused without LC | check |
| 13 | hit answered before the earlier miss | check |
| 14 | TLB round robin: %0d %0d %0d %0d | check |
| 15 | response order of the eight %016h | check |
| 16 | all contexts open: la_ready low | check |
| 17 | ninth request held | check |
| 18 | ninth request served after an LC | check |
| 19 | every LC matched | check |
| 20 | duplicate ID: no response, mask 01 | check |
| 21 | the open translation still completes | check |
| 22 | second LC for an ID | check |
| 23 | LC for an unknown ID | check |
| 24 | LC after a fault | check |
| 25 | LC before the response | check |
| 26 | the translation completes normally afterwards | check |
| 27 | lr_ready low: response waits | check |
| 28 | LR held stable for %0d clocks | check |
| 29 | six responses under back-pressure | check |
| 30 | no error in the burst | check |
| 31 | golden: LA waits %0d, LC waits %0d | check |
| 32 | reset clears the unit | check |
| 33 | reset closed every context | check |
| 34 | TLB empty after reset | check |
| 35 | page 6 write PERMFAULT, page 7 write OKAY | check |

## 3. UVM 測試平台內容

UVM agent test（`lti_func_test`：directed + constrained-random 流量，scoreboard 以 DUT 模型的參考模型逐筆比對，並比對 driver 與 monitor 的 transaction）在 Verilator 上以 `python3 tools/run_uvm_tests.py LTI-VIP` 執行；agent 由 `tools/gen_uvm_agents.py` 依 `tools/uvm_agents/` 的協定 spec 產生。

| 項目 | 數量 | 名稱 |
|---|---|---|
| UVM tests | 2 | `lti_base_test`, `lti_func_test` |
| Sequences | 3 | `lti_base_sequence`, `lti_directed_sequence`, `lti_transaction` |
| SVA（assert / cover property） | 10 / 5 | - |
| Covergroups / coverpoints | 1 / 6 | |

## 4. 充分度判定與缺口

判定：**✅ Sufficient**（35 個 check，mutation score 100%）。

無已知缺口。

