# ATB 測試套件（ATB-UVM-VIP）

> 由 `tools/gen_test_suite_docs.py` 依 VIP 內容、`func_report.csv` 與 `mutation_report.csv` 自動產生，請勿手動修改。

## 1. 概要

| 項目 | 內容 |
|---|---|
| 類別 | Debug |
| 類型 | UVM VIP |
| 功能測試 | 1 個檔案，28 個 check，全部通過 |
| Mutation | 28/28 個 mutant 被偵測（100%） |
| 判定 | **✅ Sufficient**（28 個 check，mutation score 100%） |

## 2. 可執行的功能測試

執行：`python3 tools/run_func_tests.py ATB-UVM-VIP`（Icarus Verilog 或 Verilator 5.054）。

### `tb/smoke_func_tb.sv`

結果：**PASS**（iverilog，28 checks）

模型合約與範圍（摘自測試檔頭）：

```text
Functional smoke testbench (ATB DUT model)
```

| # | Check | 類型 |
|---|---|---|
| 1 | idle in reset | check |
| 2 | asleep right after reset | check |
| 3 | asleep: ATREADY low | check |
| 4 | ATREADY not in the clock ATWAKEUP rises | check |
| 5 | awake: ATREADY high | check |
| 6 | 1 + 2 + 3 + 4 bytes on the trace port (%0d) | check |
| 7 | ATBYTES 0 and 1 | check |
| 8 | ATBYTES 2: three lanes | check |
| 9 | ATBYTES 3: four lanes | check |
| 10 | IDs 0x00 and 0x70-0x7F dropped, 0x01 / 0x6F kept | check |
| 11 | ten beats accepted | check |
| 12 | AFVALID after the 10th beat | check |
| 13 | AFVALID held until AFREADY | check |
| 14 | AFVALID dropped after the handshake | check |
| 15 | flush marker after every byte accepted up to AFREADY, before later bytes | check |
| 16 | AFVALID again after 10 more beats | check |
| 17 | a flush of an empty FIFO: just the marker | check |
| 18 | no SYNCREQ yet | check |
| 19 | FIFO full: ATREADY wait states (%0d) | check |
| 20 | 48 bytes in order, none lost | check |
| 21 | SYNCREQ after beat 32 (at %0d, %0d) | check |
| 22 | flush request pending after beat 30 | check |
| 23 | ATWAKEUP low: ATREADY low | check |
| 24 | second SYNCREQ after beat 64 | check |
| 25 | ATREADY wait states %0d | check |
| 26 | reset clears the trace port and the flush request | check |
| 27 | ATWAKEUP still high: awake again after reset | check |
| 28 | reset emptied the FIFO | check |

## 3. UVM 測試平台內容

UVM agent test（`atb_func_test`：directed + constrained-random 流量，scoreboard 以 DUT 模型的參考模型逐筆比對，並比對 driver 與 monitor 的 transaction）在 Verilator 上以 `python3 tools/run_uvm_tests.py ATB-UVM-VIP` 執行；agent 由 `tools/gen_uvm_agents.py` 依 `tools/uvm_agents/` 的協定 spec 產生。

| 項目 | 數量 | 名稱 |
|---|---|---|
| UVM tests | 2 | `atb_base_test`, `atb_func_test` |
| Sequences | 3 | `atb_base_sequence`, `atb_directed_sequence`, `atb_transaction` |
| SVA（assert / cover property） | 9 / 5 | - |
| Covergroups / coverpoints | 1 / 6 | |

## 4. 充分度判定與缺口

判定：**✅ Sufficient**（28 個 check，mutation score 100%）。

無已知缺口。

