# LPDDR 測試套件（LPDDR-VIP）

> 由 `tools/gen_test_suite_docs.py` 依 VIP 內容、`func_report.csv` 與 `mutation_report.csv` 自動產生，請勿手動修改。

## 1. 概要

| 項目 | 內容 |
|---|---|
| 類別 | Memory |
| 類型 | UVM VIP |
| 功能測試 | 1 個檔案，21 個 check，全部通過 |
| Mutation | 5/5 個 mutant 被偵測（100%） |
| 判定 | **✅ Sufficient**（21 個 check，mutation score 100%） |

## 2. 可執行的功能測試

執行：`python3 tools/run_func_tests.py LPDDR-VIP`（Icarus Verilog 或 Verilator 5.054）。

### `tb/func_mem_tb.sv`

結果：**PASS**（verilator，21 checks）

模型合約與範圍（摘自測試檔頭）：

```text
func_mem_tb.sv -- self-checking functional test for the LPDDR memory model
(lpddr_mem_model, flattened by smoke/flatten.py). Run: python3 tools/run_func_tests.py LPDDR-VIP

Model contract (from LPDDR-VIP/tb_top.sv):
   Commands on CA[5:0] with CS high: ACT 010bbb, WR 101bbb, RD 100bbb,
   PRE 011bbb, REF 110000 (bbb = bank). ACT is followed by two CA cycles
   with the row (R[11:6], R[5:0]), RD / WR by one with the start column
   C[9:4] (cs low in those cycles).
   WR/RD start a 16-beat burst at column c, beat i at column c+i. Write
   beat 0 is sampled TCWL=11 clocks after the command, read beat 0 is
   driven TCL=22 clocks after it; one beat per clock.
dq is a variable shared by the model and the controller in the original
interface, so the test writes it hierarchically (u_dut.vif_dq) exactly as
the UVM driver writes vif.dq.
```

| # | Check | 類型 |
|---|---|---|
| 1 | burst write reads back beat-for-beat in order | check |
| 2 | read data not driven before TCL | check |
| 3 | read data not driven past the burst | check |
| 4 | second burst overwrites the first | check |
| 5 | bank 0 unaffected by other banks | check |
| 6 | bank 1 holds its own burst | check |
| 7 | bank 6 holds its own burst | check |
| 8 | bank data retained across PRE/ACT | check |
| 9 | another row of the bank starts empty | check |
| 10 | second row holds its own burst | check |
| 11 | first row kept its burst | check |
| 12 | column 0x10 holds its own burst | check |
| 13 | column 0 unaffected by column 0x10 | check |
| 14 | last column (0x3F0) holds its burst | check |
| 15 | data retained across REFRESH | check |
| 16 | write while chip deselected is ignored | check |
| 17 | command during reset had no effect | check |
| 18 | fresh bank: burst written | check |
| 19 | burst write does not spill into the next burst's columns | check |
| 20 | REFRESH does not drive dq | check |
| 21 | 24 random bursts match the reference | check |

## 3. UVM 測試平台內容

UVM 測試需商用模擬器（VCS / Xcelium / Questa）執行；開源流程只做 elaboration（L1a）。

| 項目 | 數量 | 名稱 |
|---|---|---|
| UVM tests | 5 | `memory_base_test`, `memory_directed_test`, `memory_lpddr_data_err_test`, `memory_lpddr_timing_err_test`, `memory_coverage_regression_test` |
| Sequences | 22 | `ddr_seq_item`, `hbm_seq_item`, `ufs_seq_item`, `unipro_seq_item`, `emmc_seq_item`, `onfi_seq_item`, `sd_seq_item`, `lpddr_seq_item`, `lpddr_base_seq`, `lpddr_rw_seq`, `lpddr_write_seq`, `lpddr_read_seq`, `lpddr_refresh_seq`, `lpddr_bank_conflict_seq`, `lpddr_back_to_back_seq`, `lpddr_page_hit_seq`, `lpddr_page_miss_seq`, `lpddr_stress_seq`, `lpddr_data_seq`, `lpddr_regression_seq` |
| SVA（assert / cover property） | 29 / 25 | `assert_p_lpddr_cmd_valid`, `cover_p_lpddr_cmd_valid`, `assert_p_lpddr_addr_valid`, `cover_p_lpddr_addr_valid`, `assert_p_lpddr_data_valid`, `cover_p_lpddr_data_valid`, `assert_p_lpddr_no_x`, `cover_p_lpddr_no_x`, `assert_p_lpddr_tRCD`, `cover_p_lpddr_tRCD`, `assert_p_lpddr_tRP`, `cover_p_lpddr_tRP` … |
| Covergroups / coverpoints | 10 / 27 | |

## 4. 充分度判定與缺口

判定：**✅ Sufficient**（21 個 check，mutation score 100%）。

無已知缺口。

