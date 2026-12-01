# Avalon-ST 測試套件（Avalon_ST-UVM-VIP）

> 由 `tools/gen_test_suite_docs.py` 依 VIP 內容、`func_report.csv` 與 `mutation_report.csv` 自動產生，請勿手動修改。

## 1. 概要

| 項目 | 內容 |
|---|---|
| 類別 | Interconnect |
| 類型 | UVM VIP |
| 功能測試 | 1 個檔案，27 個 check，全部通過 |
| Mutation | 25/25 個 mutant 被偵測（100%） |
| 判定 | **✅ Sufficient**（27 個 check，mutation score 100%） |

## 2. 可執行的功能測試

執行：`python3 tools/run_func_tests.py Avalon_ST-UVM-VIP`（Icarus Verilog 或 Verilator 5.054）。

### `tb/smoke_func_tb.sv`

結果：**PASS**（iverilog，27 checks）

模型合約與範圍（摘自測試檔頭）：

```text
Functional smoke testbench (Avalon-ST DUT model)
```

| # | Check | 類型 |
|---|---|---|
| 1 | idle in reset | check |
| 2 | ready after reset | check |
| 3 | the beat sent without a ready clock was not taken | check |
| 4 | one-beat packet: SOP + EOP, empty 2 | check |
| 5 | 5-beat packet on channel 1 | check |
| 6 | error of beat 2 and empty 3 on the endofpacket beat only | check |
| 7 | endofpacket closed the packet: later beats without startofpacket are dropped | check |
| 8 | channel 2 (maxChannel), error[1] on beat 0 | check |
| 9 | 16 beats pass whole | check |
| 10 | 20 beats: the first 16 are output | check |
| 11 | truncated: error[1], the dropped beat's error[0], empty 0 | check |
| 12 | 17 beats: truncated | check |
| 13 | channel 3 above maxChannel: dropped | check |
| 14 | beats without startofpacket dropped, the next packet passes | check |
| 15 | startofpacket inside a packet: the open packet is aborted, its error not carried | check |
| 16 | one-beat packet on channel 3 dropped | check |
| 17 | asi_ready was high in the endofpacket clock: one more beat allowed | check |
| 18 | asi_ready low the clock after endofpacket | check |
| 19 | the beat in the ready allowance was not lost | check |
| 20 | the source honoured readyLatency 1 (only the deliberate beat after reset broke it) | check |
| 21 | first beat presented and held | check |
| 22 | second beat held | check |
| 23 | output held stable until aso_ready | check |
| 24 | four packets in order | check |
| 25 | ready low %0d, output idle %0d, beats in %0d | check |
| 26 | reset: no output, not ready | check |
| 27 | reset closed the open packet: beats without SOP dropped | check |

## 3. UVM 測試平台內容

UVM agent test（`avalon_st_func_test`：directed + constrained-random 流量，scoreboard 以 DUT 模型的參考模型逐筆比對，並比對 driver 與 monitor 的 transaction）在 Verilator 上以 `python3 tools/run_uvm_tests.py Avalon_ST-UVM-VIP` 執行；agent 由 `tools/gen_uvm_agents.py` 依 `tools/uvm_agents/` 的協定 spec 產生。

| 項目 | 數量 | 名稱 |
|---|---|---|
| UVM tests | 2 | `avalon_st_base_test`, `avalon_st_func_test` |
| Sequences | 3 | `avalon_st_base_sequence`, `avalon_st_directed_sequence`, `avalon_st_transaction` |
| SVA（assert / cover property） | 10 / 4 | - |
| Covergroups / coverpoints | 1 / 6 | |

## 4. 充分度判定與缺口

判定：**✅ Sufficient**（27 個 check，mutation score 100%）。

無已知缺口。

