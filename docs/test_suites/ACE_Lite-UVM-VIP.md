# ACE-Lite 測試套件（ACE_Lite-UVM-VIP）

> 由 `tools/gen_test_suite_docs.py` 依 VIP 內容、`func_report.csv` 與 `mutation_report.csv` 自動產生，請勿手動修改。

## 1. 概要

| 項目 | 內容 |
|---|---|
| 類別 | AMBA |
| 類型 | UVM VIP |
| 功能測試 | 1 個檔案，137 個 check，全部通過 |
| Mutation | 28/28 個 mutant 被偵測（100%） |
| 判定 | **✅ Sufficient**（137 個 check，mutation score 100%） |

## 2. 可執行的功能測試

執行：`python3 tools/run_func_tests.py ACE_Lite-UVM-VIP`（Icarus Verilog 或 Verilator 5.054）。

### `tb/smoke_func_tb.sv`

結果：**PASS**（iverilog，137 checks）

模型合約與範圍（摘自測試檔頭）：

```text
Functional smoke testbench (ACE-Lite DUT model)
```

| # | Check | 類型 |
|---|---|---|
| 1 | %0d R beats arrived | check |
| 2 | %0d B responses arrived | check |
| 3 | idle in reset | check |
| 4 | WriteNoSnoop: BRESP OKAY, BID | check |
| 5 | ReadNoSnoop: data, RID, RLAST | check |
| 6 | System-domain write strobes (%h) | check |
| 7 | 8-beat INCR burst | check |
| 8 | ReadOnce of a line with no copy reads memory | check |
| 9 | WriteUnique OKAY | check |
| 10 | ReadOnce sees the merged copy (line filled from memory) | check |
| 11 | ReadNoSnoop still reads memory (copy not written back) | check |
| 12 | CleanShared: a single R beat with RLAST | check |
| 13 | CleanShared wrote the dirty line back | check |
| 14 | the write back stopped at the end of the line | check |
| 15 | after CleanShared the clean copy is still read by ReadOnce | check |
| 16 | CleanInvalid: one beat OKAY | check |
| 17 | CleanInvalid wrote back the dirty copy; ReadOnce now reads memory | check |
| 18 | WriteUnique to a new line | check |
| 19 | MakeInvalid: one beat OKAY | check |
| 20 | MakeInvalid discarded the dirty data (memory value again) | check |
| 21 | WriteLineUnique OKAY | check |
| 22 | ReadOnce of the WriteLineUnique line | check |
| 23 | WriteLineUnique stays in the copy | check |
| 24 | WRAP4 read from 0x218 wraps at 32 bytes | check |
| 25 | WRAP2 write from 0x228 | check |
| 26 | WRAP16 from 0x230 wraps at 128 bytes | check |
| 27 | reserved ARSNOOP: SLVERR on every beat | check |
| 28 | CleanShared in the System domain: rejected, SLVERR on all ARLEN + 1 beats | check |
| 29 | ReadNoSnoop in the System domain with Normal Non-cacheable is OKAY | check |
| 30 | System domain with a cacheable AxCACHE: SLVERR | check |
| 31 | ReadOnce with Device AxCACHE: SLVERR | check |
| 32 | WRAP of 3 beats: SLVERR | check |
| 33 | FIXED burst: SLVERR | check |
| 34 | WriteLineUnique in the Non-shareable domain: SLVERR | check |
| 35 | reserved AWSNOOP: SLVERR | check |
| 36 | WriteUnique with Device AxCACHE: SLVERR | check |
| 37 | reserved burst: SLVERR | check |
| 38 | the rejected writes changed nothing | check |
| 39 | read at 0x400: DECERR | check |
| 40 | burst from 0x3F8: OKAY then DECERR | check |
| 41 | write burst into 0x400: BRESP DECERR | check |
| 42 | its in-range beat was written | check |
| 43 | WriteUnique at 0xC00: DECERR | check |
| 44 | CleanInvalid at 0x800: DECERR, one beat | check |
| 45 | the undecoded writes did not alias line 0 | check |
| 46 | a write barrier waits for its read barrier | check |
| 47 | a normal read passes the waiting write barrier | check |
| 48 | both barriers taken in the same clock | check |
| 49 | barrier responses: one R beat, one B, OKAY | check |
| 50 | barrier with AWLEN 1: SLVERR on B only | check |
| 51 | barrier with ARLEN 1: SLVERR on R only | check |
| 52 | a read barrier waits for its write barrier | check |
| 53 | then the pair goes through | check |
| 54 | barrier B taken, its R held | check |
| 55 | then the read behind it, both beats | check |
| 56 | the fifth transaction waits while four are queued | check |
| 57 | first read presented | check |
| 58 | RVALID / RDATA held while RREADY is low | check |
| 59 | responses in order | check |
| 60 | pipelined read data | check |
| 61 | a read queued after a write returns the new data | check |
| 62 | wait states AW %0d AR %0d W %0d | check |
| 63 | reset clears the responses | check |
| 64 | reset clears the memory | check |
| 65 | reset clears the copies | check |
| 66 | no copy of line 0 after reset: ReadOnce reads memory | check |
| 67 | no dirty copy after reset: CleanShared writes nothing back | check |
| 68 | and ReadOnce reads memory | check |

## 3. UVM 測試平台內容

UVM agent test（`ace_lite_func_test`：directed + constrained-random 流量，scoreboard 以 DUT 模型的參考模型逐筆比對，並比對 driver 與 monitor 的 transaction）在 Verilator 上以 `python3 tools/run_uvm_tests.py ACE_Lite-UVM-VIP` 執行；agent 由 `tools/gen_uvm_agents.py` 依 `tools/uvm_agents/` 的協定 spec 產生。

| 項目 | 數量 | 名稱 |
|---|---|---|
| UVM tests | 2 | `ace_lite_base_test`, `ace_lite_func_test` |
| Sequences | 3 | `ace_lite_base_sequence`, `ace_lite_directed_sequence`, `ace_lite_transaction` |
| SVA（assert / cover property） | 16 / 5 | - |
| Covergroups / coverpoints | 1 / 9 | |

## 4. 充分度判定與缺口

判定：**✅ Sufficient**（137 個 check，mutation score 100%）。

無已知缺口。

