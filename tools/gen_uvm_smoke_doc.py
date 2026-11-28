#!/usr/bin/env python3
# Copyright 2026 VIP Portfolio Contributors
# SPDX-License-Identifier: Apache-2.0
"""gen_uvm_smoke_doc.py -- write docs/UVM_SMOKE.md from uvm_smoke_report.csv
(tools/run_uvm_tests.py --smoke, full run)."""
import os, sys, csv, re, collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "uvm_smoke_report.csv")
OUT = os.path.join(ROOT, "docs", "UVM_SMOKE.md")

MEANING = [
    ("PASS", "建置成功、test 跑到結束（時間 > 0），沒有 UVM_ERROR / UVM_FATAL，VIP 自己的 checker 也沒有 warning"),
    ("WARN", "建置成功、跑完、沒有 UVM_ERROR / UVM_FATAL，但 VIP 自己的 checker / SVA 發出 `UVM_WARNING`"),
    ("FAIL", "建置成功，但執行時有 UVM_ERROR / UVM_FATAL、逾時，或在時間 0 就結束（test 沒有送出任何流量）"),
    ("ERROR", "Verilator 無法建置（語法、LRM 違規或 Verilator 不支援的寫法）"),
    ("NONE", "沒有 UVM test（RTL IP 類 VIP，只有 directed testbench）"),
]


# first-problem categories, checked in order against the report detail
CAUSES = [
    ("建置", lambda r: r["result"] == "ERROR"),
    ("逾時 / log 洪水", lambda r: " timeout" in r["detail"] or "log flood" in r["detail"]),
    ("randomize 失敗", lambda r: re.search(r"RANDFAIL|[Rr]and(omization|omize\(\))? fail", r["detail"])),
    ("缺 vif / config", lambda r: re.search(r"NOVIF|vif not found|no vif|CONFIG\]", r["detail"])),
    ("scoreboard 比對不符", lambda r: re.search(r"\[\w*SB\]|\[\w+_sb\]|scoreboard|mismatch", r["detail"])),
    ("checker / SVA", lambda r: True),
]


def cause(r):
    if r["result"] not in ("FAIL", "ERROR"):
        return ""
    return next(name for name, hit in CAUSES if hit(r))


def short(detail):
    d = detail.replace(ROOT + os.sep, "")
    d = re.sub(r"build/vips/[^/]+/", "", d)
    d = re.sub(r"\s+", " ", d)
    return d.replace("|", "\\|")[:220]


def main():
    rows = list(csv.DictReader(open(SRC)))
    cnt = collections.Counter(r["result"] for r in rows)
    ran = [r for r in rows if r["result"] != "NONE"]
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import run_uvm_tests
    n_ral = sum(1 for s in run_uvm_tests.SUITES.values() if any(t.endswith("_ral_test") for t in s["tests"]))
    n_agent = len(run_uvm_tests.SUITES) - n_ral
    out = ["# 手寫 UVM 環境在 Verilator 上的首次執行（--smoke）", "",
           "本文件由 `tools/gen_uvm_smoke_doc.py` 依 `uvm_smoke_report.csv` 產生"
           "（`python3 tools/run_uvm_tests.py --smoke`，全部 VIP 約需數小時）。", "",
           "`tools/run_uvm_tests.py` 的正式 suite（%d 個 RAL VIP、%d 個產生式 agent）以外，其餘 VIP 的 " % (n_ral, n_agent) +
           "UVM 環境（driver / monitor / scoreboard / checker / covergroup）之前只做過 pyslang "
           "elaboration，從未被模擬器執行。`--smoke` 把 VIP 的全部 `.sv` 以 elab_scan 的順序"
           "（package 排在 import 它的檔案之前）、呼叫 `run_test()` 的 module 為 top 建置，"
           "執行 base test 的衍生 test（優先選名稱含 VIP 名的那個）。沒有 pass 標記可等，所以 PASS 只代表環境能建置、"
           "跑完 sequence 且沒有任何錯誤回報，**不代表** scoreboard 做了有意義的比對。", "",
           "| 結果 | 意義 | VIP 數 |", "|---|---|---|"]
    for k, m in MEANING:
        out.append("| %s | %s | %d |" % (k, m, cnt.get(k, 0)))
    out += ["", "共 %d 個 VIP，其中 %d 個有 UVM test。" % (len(rows), len(ran)), "",
            "## 失敗原因分類", "",
            "依第一個錯誤訊息粗分（FAIL / ERROR）：", "", "| 原因 | VIP 數 |", "|---|---|"]
    by = collections.Counter(cause(r) for r in ran if cause(r))
    for name, _ in CAUSES:
        if by.get(name):
            out.append("| %s | %d |" % (name, by[name]))
    out += ["", "## Verilator 5.054 的已知限制", "",
            "- `x dist {...}` 被當成硬性約束：先依權重選值，再和 inline `with { x == ... }` 衝突時整個 "
            "randomize 失敗（商用模擬器把 dist 當分布，不會失敗）。帶錯誤注入 dist 的 sequence 因此會偶發 "
            "`randomize() failed`。directed 的 `with {...}` 會先 `constraint_mode(0)` 關掉該變數的 dist 約束"
            "（DDR / LPDDR、SD、eMMC、UFS、UniPro_Mem、MIPI 家族）；JESD204、eCPRI 把 dist 拆成獨立的 `c_*_dist` "
            "約束，彼此相依的錯誤注入用 `(a == 0) -> b dist {...}` 表示。",
            "- 巢狀 rand 物件裡的 dynamic array `size()` 約束解不出來：MIPI、USB、CXL/PCIe、Ethernet/FC "
            "的 sequence 改為直接 randomize `item.txn`。",
            "- 非 rand 陣列的 `size()` 約束會把長度變數釘在目前大小（0）：DDR / HBM / LPDDR 改在 "
            "`post_randomize()` 配置 `rdata`。",
            "- 2-state：`'z` 讀成 0，所以用 `=== 1'bz` 判斷「腳位放開」的邏輯永遠不成立。SPI 用 MOSI 的 "
            "`'z` 表示 CPHA=1，monitor 與 slave model 改讀新增的 `mosi_oe`（pad output enable）。",
            "- clocking block 的 `inout` 對 `tri` 線不會驅動：ONFI 的 host 改用介面中的 `io_drv` / `io_oe` 驅動 IO 匯流排。",
            "- 在 `$urandom` 上 `case` 時每個 case item 都會重新取值：sequence 先把值存進變數再分派。",
            "- 兩次 clocking 事件之間發出的 drive 會和下一個 `@(cb)` 之後的 drive 落在同一個邊緣，而且順序不保證："
            "driver 在每個 item 開始前先 `@(vif.drv_cb)`（ONFI、HBM）。",
            "- 以 `verilator` 開頭的註解會被當成 pragma（`BADVLTPRAGMA`）。",
            "- covergroup 的 `get_coverage()` 與 enum transition bins 在 5.054 可用，但 transition 的 `[*n]` 重複不支援，需展開寫。",
            "",
            "DDR、HBM、LPDDR、UFS、eMMC、SD、ONFI、NVMe、SATA、hbm3 等已有正式 UVM test 的 VIP 由 "
            "`tools/run_uvm_tests.py` 的正式 suite 執行（CI），不在本表。",
            "",
            "## CI 閘門",
            "",
            "CI 的 L1d UVM job 以 `--smoke --strict --shard K/3` 跑本表全部 VIP：`--strict` 把 WARN 也算失敗，"
            "所以 protocol checker 以 `uvm_warning` 回報的違規會擋下 PR。正式 suite 本來就只在沒有 VIP warning 時才算 PASS。",
            "",
            "## 2026-11-14 的 36 個 WARN（#29）後來的去向",
            "",
            "| 去向 | VIP |",
            "|---|---|",
            "| 移到商用版，不在公開 repo（2026-11-15） | C_PHY、CCIX、CSI_2、D_PHY、ddr6、ddr7、DigRF、DisplayPort2、DPI、DSI、"
            "HBM5、HDMI、HSI、lpddr7、M_PHY、SoundWire、SPMI、UniPro（18 個） |",
            "| 進了正式 suite（CI；有 VIP warning 就是 FAIL） | DDR、eUSB2、HBM、I2C、ONFI、USB、USB2、USB3（8 個） |",
            "| 留在本表，之後的修正（例如 #70 的 lpddr5x checker 誤報）讓它們現在 PASS | Bluetooth5、CXS、gddr6、gddr7、hbm4、JESD204、lpddr5、"
            "lpddr5x、SPI、ToggleNAND（10 個） |",
            "",
            "## 逐 VIP 結果", "", "| VIP | Test | 結果 | 原因 | 第一個問題 |", "|---|---|---|---|---|"]
    order = {k: i for i, (k, _) in enumerate(MEANING)}
    for r in sorted(ran, key=lambda r: (order.get(r["result"], 9), r["vip"].lower())):
        out.append("| %s | `%s` | %s | %s | %s |" % (r["vip"], r["test"], r["result"], cause(r),
                                                   short(r["detail"])))
    none = sorted(r["vip"] for r in rows if r["result"] == "NONE")
    if none:
        out += ["", "沒有 UVM test：" + "、".join(none) + "。"]
    open(OUT, "w").write("\n".join(out) + "\n")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
