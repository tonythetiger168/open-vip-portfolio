# open-vip-portfolio on minisim (msim)

minisim 的 `tools/mvip.py` 用本倉庫 `tools/run_uvm_tests.py` 的檔案清單、top、測試與通過規則，
只把 Verilator 換成 `msim -uvm --single-unit`：

```sh
git clone https://github.com/tonythetiger168/minisim && cmake -S minisim -B minisim/build -DMINISIM_WITH_SLANG=ON && cmake --build minisim/build -j
git clone --depth 1 --branch 2020.3.1 https://github.com/accellera-official/uvm-core
export UVM_HOME=$PWD/uvm-core MSIM=$PWD/minisim/build/msim
python3 minisim/tools/mvip.py --portfolio open-vip-portfolio --csv mvip.csv
```

## 結果（2026-12-11，minisim 1cf24eae）

| 階段 | PASS | FAIL | 合計 |
|---|---|---|---|
| 修正前 | 122 | 10 | 132 |
| 修正後 | **132** | 0 | 132 |

完整逐項結果：[`reports/minisim/mvip_2026-12-11.csv`](../reports/minisim/mvip_2026-12-11.csv)。

## 10 個失敗的原因與修正

全部是 VIP / 測試平台的問題，不是 minisim 的問題。共同原因：msim 是 4-state 模擬器，
沒有初值的 `logic` / `time` 變數與沒人驅動的訊號是 X；Verilator 是 2-state，同樣的變數是 0，
所以在 Verilator 上看不出來。

| VIP | 測試 | 症狀（msim） | 原因 | 修正 |
|---|---|---|---|---|
| AXI-VIP | `amba_ral_test`, `amba_axi_cov_test` | `R beat with RID x`，ral_test 卡到逾時 | `amba_txn.id` 沒初值，RAL adapter 不設 ID，ARID/AWID 送出 X | `id`、`cache`、`prot` 初值 0 |
| AHB-VIP | `amba_ral_test`, `amba_ahb_cov_test` | scoreboard `mismatch ... m=x` | `amba_txn.id`（HMASTER）沒初值，`==` 比較 X 不成立 | 同上 |
| APB-VIP | `amba_ral_test`, `amba_apb_strb_test`, `amba_apb_cov_test` | scoreboard `mismatch ... auser=xx` | `amba_txn.auser`（PAUSER）沒初值 | `auser`、`buser`、`cache`、`prot` 初值 0 |
| USB2-VIP | `usb2_link_test` | `frame x.0, predicted x.0` | 主機序列的 `h_fr` / `h_uf` 沒初值，SOF 帶 X 幀號 | 初值 0 |
| USB-VIP | `usb_family_test` | 同 USB2；修正後 35221 個 `[USB_L2] Frame 0-2047` 警告 | 同 USB2；另外 family 測試只跑 link-layer agent，USB 2.0 MAC 匯流排的主機端沒有驅動者 | 同 USB2；`tb/top_tb.sv` 把 `mac_valid/sop/eop/frame_num` 綁 0 |
| LTI-VIP | `lti_func_test` | `LTI response for ID 0xff with no request` | 驅動器 `time freed_at[256]` 沒初值；`time` 是 4-state，`freed_at[id] != $time` 為 X，`unused_id()` 找不到空 ID，回傳 -1，送出 ID 0xff | `freed_at` 初值 0（`tools/uvm_agents/lti.py` 與 zip 一起改） |

修正後的 6 個 VIP 在 Verilator 5.054 + uvm-core 2020.3.1 上照樣通過；三個 AMBA RAL 測試的 checks 數（1586 / 2242 / 1074）與 `docs/RAL.md` 記錄的相同。
初值都取 0，正是 Verilator 原本給的值，所以 Verilator 上的行為不變。
