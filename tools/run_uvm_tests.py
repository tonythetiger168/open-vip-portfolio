#!/usr/bin/env python3
# Copyright 2026 VIP Portfolio Contributors
# SPDX-License-Identifier: Apache-2.0
"""run_uvm_tests.py [VIP ...] [--test NAME[,NAME...]] [--smoke [--strict]] [--shard K/N] -- build a VIP's UVM
testbench with Verilator and run its UVM tests (default: the RAL test).

The UVM environment (agent, env, register model, tests, tb/top_tb.sv) is
compiled against Accellera uvm-core ($UVM_CORE, else <repo>/uvm-core/src)
with ``verilator --binary --timing +define+UVM_NO_DPI``. Verilator needs no
licence, but builds take a few minutes per VIP (uvm-core is recompiled each
time) and its constraint solver (z3, from tools/install_tools.sh) does not
handle every inline constraint the random sequences use, so only tests that
need no randomize() are run by default.

A test passes when the simulation finishes, reports no UVM_ERROR/UVM_FATAL
and no UVM_WARNING from the VIP's own code (its protocol checkers / SVA warn
rather than error, and legal register traffic must not trip them), and
prints ``RAL_PASS checks=<n>`` (RAL tests), ``SB_PASS checks=<n>`` (the
agent tests of the template-built VIPs: scoreboard checks against the
reference model of the DUT) or ``COV_PASS checks=<n>`` (the memory VIPs'
coverage regressions: the covergroup goal of the VIP's protocol is met). Output: one line per test
``UVM_PASS|UVM_FAIL|UVM_ERROR <VIP>/<test> -- detail`` and, for a full run,
``uvm_report.csv`` (vip,test,result,checks,detail) in the repo root.
Exit status is non-zero when any test fails or cannot be built.

--smoke runs the VIPs that have no checked suite above: every .sv file of the
VIP is compiled in tools/elab_scan.py order, packages before their importers
(top: the module that calls run_test()), and the first test derived from the
VIP's base test (``class ... extends uvm_test``; the base test itself usually
starts no sequence), or --test, is run. There is no pass marker to wait for,
so this only shows that the environment builds, runs its sequence to
completion (past time 0) and reports no error: one line per VIP
``UVM_SMOKE_PASS|UVM_SMOKE_WARN|UVM_SMOKE_FAIL|UVM_SMOKE_ERROR <VIP>/<test>``
(WARN: finished without errors, but the VIP's own checkers warned) and
``uvm_smoke_report.csv`` (a run on some VIPs updates their rows; tools/
gen_uvm_smoke_doc.py renders it as docs/UVM_SMOKE.md).
--strict (with --smoke) also counts WARN as a failure, so a protocol checker
that reports a violation with `uvm_warning fails the run (CI uses it).
--shard K/N keeps every N-th VIP starting at the K-th (0-based) of the list,
so CI can split a full run over N jobs; a shard of a full run still writes
its report, holding only that shard's rows.
Env: VIPS_DIR (default build/vips), VERILATOR (default verilator on PATH),
     UVM_JOBS (verilator -j, default nproc).
"""
import os, re, sys, csv, glob, shutil, subprocess, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIPS = os.environ.get("VIPS_DIR", os.path.join(ROOT, "build", "vips"))
UVM = os.environ.get("UVM_CORE", os.path.join(ROOT, "uvm-core", "src"))
WORK = os.path.join(ROOT, "build", "uvm")
REPORT = os.path.join(ROOT, "uvm_report.csv")
SMOKE_REPORT = os.path.join(ROOT, "uvm_smoke_report.csv")

# AMBA family: one shared amba_vip_if / amba_vip_pkg layout per VIP
AMBA_FILES = ["rtl/amba_vip_if.sv", "vip/base/amba_vip_pkg.sv", "env/amba_env.sv",
              "tests/amba_tests.sv", "tb/top_tb.sv"]
AMBA_INCS = ["vip/base", "vip/apb", "vip/ahb", "vip/axi", "rtl", "rtl/sva", "env", "tests", "tb"]

# VIPs with a UVM register model and the tests to run on Verilator
SUITES = {
    "APB-VIP": dict(files=AMBA_FILES, incs=AMBA_INCS,
                    tests=["amba_ral_test", "amba_apb_strb_test", "amba_apb_cov_test"]),
    "AHB-VIP": dict(files=AMBA_FILES, incs=AMBA_INCS, tests=["amba_ral_test", "amba_ahb_cov_test"]),
    "AXI-VIP": dict(files=AMBA_FILES, incs=AMBA_INCS, tests=["amba_ral_test", "amba_axi_cov_test"]),
    "OCP-VIP": dict(files=["common/common_pkg.sv", "ocp/ocp_defs.sv", "ocp/ocp_if.sv",
                           "ocp/ocp_pkg.sv", "env/ocp_env.sv", "tests/ocp_tests.sv",
                           "tb/top_tb.sv"],
                    incs=["common", "ocp", "env", "tests", "tb"], tests=["ocp_ral_test"]),
    "TileLink-VIP": dict(files=["common/common_pkg.sv", "tilelink/tilelink_defs.sv",
                                "tilelink/tilelink_if.sv", "tilelink/tilelink_pkg.sv",
                                "env/tilelink_env.sv", "tests/tilelink_tests.sv", "tb/top_tb.sv"],
                         incs=["common", "tilelink", "env", "tests", "tb"],
                         tests=["tilelink_ral_test", "tilelink_cov_test"]),
    # serial register-access VIPs (docs/RAL.md section 8)
    "AVSBus-VIP": dict(files=["common/common_pkg.sv", "avsbus/avsbus_defs.sv", "avsbus/avsbus_if.sv",
                       "avsbus/avsbus_pkg.sv", "env/avsbus_env.sv", "tests/avsbus_tests.sv", "tb/top_tb.sv"],
                incs=["common", "avsbus", "env", "tests", "tb"], tests=["avsbus_ral_test"]),
    "I2C-VIP": dict(files=["common/common_pkg.sv", "i2c/i2c_defs.sv", "i2c/i2c_if.sv",
                       "i2c/i2c_pkg.sv", "env/i2c_env.sv", "tests/i2c_tests.sv", "tb/top_tb.sv"],
                incs=["common", "i2c", "env", "tests", "tb"], tests=["i2c_ral_test"]),
}

# The template-built agents (tools/uvm_agents/<prefix>.py, rendered by
# tools/gen_uvm_agents.py) share one layout: <dir>/<p>_{defs,if,pkg}.sv,
# env/<p>_env.sv, tests/<p>_tests.sv, <dir>/sva/*.sv. Their <p>_func_test runs
# directed + random traffic against the tb/top_tb.sv DUT model.
def agent_suites():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from gen_uvm_agents import all_specs
    out = {}
    for vip, s in all_specs().items():
        d, p = s["dir"], s["p"]
        out[vip] = dict(
            files=["common/common_pkg.sv", "%s/%s_defs.sv" % (d, p), "%s/%s_if.sv" % (d, p),
                   "%s/%s_pkg.sv" % (d, p), "env/%s_env.sv" % p, "tests/%s_tests.sv" % p,
                   "%s/sva/%s_compliance_checker.sv" % (d, p), "tb/top_tb.sv"],
            incs=[d, d + "/sva", "common", "env", "tests", "tb"],
            tests=["%s_func_test" % p] + (["%s_ral_test" % p] if s.get("ral") else []))
    return out

SUITES.update(agent_suites())

# HBM3: the UVM controller agent on the row / column buses (both CK edges)
# and data paths of the JESD238 device model (hbm3_vip/tb/hbm3_dev_model.sv).
SUITES["hbm3-VIP"] = dict(
    files=["hbm3_vip/vip/hbm3/hbm3_defs.sv", "hbm3_vip/rtl/hbm3_if.sv", "hbm3_vip/vip/hbm3/hbm3_pkg.sv",
           "hbm3_vip/env/hbm3_env.sv", "hbm3_vip/tests/hbm3_test.sv",
           "hbm3_vip/vip/hbm3/sva/hbm3_compliance_checker.sv", "hbm3_vip/tb/hbm3_dev_model.sv",
           "hbm3_vip/tb/tb_top.sv"],
    top="tb_top",
    incs=["hbm3_vip/vip/hbm3", "hbm3_vip/vip/hbm3/sva", "hbm3_vip/rtl", "hbm3_vip/env",
          "hbm3_vip/tests", "hbm3_vip/tb"],
    tests=["hbm3_func_test"])

# DDR5: the UVM controller agent drives CS_n / CA[13:0] into the pin-level
# command decoder and the JESD79-5 device model (ddr5_dev/tb), DDR5-4800B.
SUITES["DDR5-VIP"] = dict(
    files=["common/common_pkg.sv", "ddr5/ddr5_defs.sv", "ddr5/ddr5_if.sv", "ddr5/ddr5_pkg.sv",
           "env/ddr5_env.sv", "tests/ddr5_tests.sv", "ddr5/sva/ddr5_compliance_checker.sv",
           "ddr5_dev/tb/ddr5_ca_decoder_model.sv", "ddr5_dev/tb/ddr5_dev_model.sv", "tb/top_tb.sv"],
    incs=["ddr5", "ddr5/sva", "ddr5_dev/tb", "common", "env", "tests", "tb"],
    tests=["ddr5_func_test"])

# NVMe: the UVM host agent rings SQ tail doorbells into the controller model
# in tb/top_tb.sv and checks each completion status (Invalid Queue Identifier
# above queue 7).
SUITES["NVMe-VIP"] = dict(
    files=["common/common_pkg.sv", "nvme/nvme_if.sv", "nvme/nvme_pkg.sv", "env/multi_protocol_stubs.sv",
           "env/env_pkg.sv", "tests/nvme_tests.sv", "regression/sva/nvme_compliance_checker.sv",
           "regression/vip/nvme/nvme_data_integrity_checker.sv", "regression/vip/nvme/nvme_error_checker.sv",
           "regression/vip/nvme/nvme_protocol_checker.sv", "regression/vip/nvme/nvme_timing_checker.sv",
           "tb/top_tb.sv"],
    incs=["nvme", "common", "env", "tests", "regression/sva", "regression/vip/nvme"],
    tests=["nvme_func_test"])

# SATA: the UVM device agent accepts Register H2D FISes from the host model in
# tb/top_tb.sv, with and without SYNC hold-off, against a host reference model.
SUITES["SATA-VIP"] = dict(
    files=["common/common_pkg.sv", "sata/sata_if.sv", "sata/sata_pkg.sv", "env/multi_protocol_stubs.sv",
           "env/env_pkg.sv", "tests/sata_tests.sv", "regression/sva/sata_compliance_checker.sv",
           "regression/vip/sata/sata_data_integrity_checker.sv", "regression/vip/sata/sata_error_checker.sv",
           "regression/vip/sata/sata_protocol_checker.sv", "regression/vip/sata/sata_timing_checker.sv",
           "tb/top_tb.sv"],
    incs=["sata", "common", "env", "tests", "regression/sva", "regression/vip/sata"],
    tests=["sata_func_test"])

# Memory VIPs on the shared memory_env: the coverage regression must close the
# covergroup goal of the VIP's own protocol (100%; unreachable bins are
# ignore_bins with a REACHABILITY note) and prints COV_PASS. Verilator 5.054
# measures get_coverage() and builds enum transition bins, so the goal is
# enforced here (5.052 reported 0 and the check was skipped on Verilator).
# The file list is the --smoke one (every .sv in package order).
MEMORY_COV_SUITES = {
    "DDR-VIP": ["memory_coverage_regression_test", "memory_ddr_data_err_test", "memory_ddr_timing_err_test"],
    "HBM-VIP": ["memory_coverage_regression_test", "memory_hbm_data_err_test", "memory_hbm_timing_err_test"],
    "LPDDR-VIP": ["memory_coverage_regression_test", "memory_lpddr_data_err_test", "memory_lpddr_timing_err_test"],
    "UFS-VIP": ["memory_coverage_regression_test"],
    "eMMC-VIP": ["memory_coverage_regression_test"],
    "SD-VIP": ["memory_coverage_regression_test"],
    "ONFI-VIP": ["memory_coverage_regression_test", "onfi_deep_test"],
}

# USB family: the protocol's link / protocol layer agent runs against the
# VIP's device model (tb/<proto>_smoke_model.sv) with the compliance checker
# on the same interface. File list as for --smoke.
USB_SUITES = {
    "USB-VIP": ["usb_family_test"],
    "USB2-VIP": ["usb2_link_test"],
    "USB3-VIP": ["usb3_link_test"],
    "USB_PD-VIP": ["usb_pd_link_test"],
    "USB4-VIP": ["usb4_link_test"],
    "eUSB2-VIP": ["eusb2_link_test"],
}

def usb_suites():
    out = {}
    for vip, tests in USB_SUITES.items():
        if os.path.isdir(os.path.join(VIPS, vip)):
            s = smoke_suite(vip)
            out[vip] = dict(files=s["files"], incs=s["incs"], top=s["top"], tests=tests)
    return out

def memory_cov_suites():
    out = {}
    for vip, tests in MEMORY_COV_SUITES.items():
        if os.path.isdir(os.path.join(VIPS, vip)):
            s = smoke_suite(vip)
            out[vip] = dict(files=s["files"], incs=s["incs"], top=s["top"], tests=tests)
    return out

# The SoC subsystem VIPs and the AXI4 manager-port kit (tools/gen_soc_subsys_vips.py)
# ship common/ssv_pkg.sv, a Verilator filelist sim/<p>.f and sim/testlist.txt;
# every test in the list runs (SB_PASS / RAL_PASS markers).
def soc_subsys_suites():
    out = {}
    for vdir in sorted(glob.glob(os.path.join(VIPS, "*"))):
        tl = os.path.join(vdir, "sim", "testlist.txt")
        fl = sorted(glob.glob(os.path.join(vdir, "sim", "*.f")))
        if not (os.path.exists(os.path.join(vdir, "common", "ssv_pkg.sv")) and os.path.exists(tl) and fl):
            continue
        files, incs = [], []
        for ln in open(fl[0]):
            ln = ln.strip()
            if not ln or ln.startswith("//"):
                continue
            if ln.startswith("+incdir+"):
                incs.append(ln[len("+incdir+"):])
            elif not ln.startswith("+"):
                files.append(ln)
        tests = [l.split()[0] for l in open(tl) if l.strip() and not l.lstrip().startswith("#")]
        out[os.path.basename(vdir)] = dict(files=files, incs=incs, tests=tests)
    return out

SUITES.update(soc_subsys_suites())

def pkg_order(files):
    """Stable reorder so that a file declaring ``package P`` (or a $unit class)
    comes before every file that imports P (or names the class); elab_scan's
    order puts interfaces first, pyslang tolerates a forward reference,
    Verilator does not."""
    prov, need, words, incs = {}, {}, {}, set()
    for f in files:
        src = re.sub(r"//[^\n]*", "", open(f, errors="replace").read())
        prov[f] = set(re.findall(r"^\s*package\s+(\w+)\s*;", src, re.M))
        need[f] = set(re.findall(r"\bimport\s+(\w+)\s*::", src)) - prov[f]
        words[f] = set(re.findall(r"\w+", src))
        incs.update(os.path.basename(i) for i in re.findall(r'`include\s+"([^"]+)"', src))
    for f in files:
        if not prov[f] and os.path.basename(f) not in incs:
            # a class declared in $unit (outside any package, and not a file
            # some package `includes) must also come before the files using it
            src = re.sub(r"//[^\n]*", "", open(f, errors="replace").read())
            prov[f] = set(re.findall(r"^\s*(?:virtual\s+)?class\s+(\w+)", src, re.M))
    # ...unless some file imports a package into $unit: the files after it
    # rely on that import, so their order must stay as it is
    if not any(re.search(r"^import\s+(?!uvm_pkg\b)", open(f, errors="replace").read(), re.M) for f in files):
        unit = set().union(*prov.values()) if prov else set()
        for f in files:
            need[f] |= (words[f] & unit) - prov[f]
    out, done = [], set()
    def visit(f, stack):
        if f in done or f in stack:
            return
        stack.add(f)
        for g in files:
            if g != f and prov[g] & need[f]:
                visit(g, stack)
        done.add(f)
        out.append(f)
    for f in files:
        visit(f, set())
    return out

def smoke_suite(vip):
    """Generic suite for --smoke: the elab_scan file order, every directory as
    an include path, and the VIP's base test (None when it has no UVM test)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import elab_scan
    vdir = os.path.join(VIPS, vip)
    files, allsv = elab_scan.ordered(vdir)
    base, top = None, "top_tb"
    for f in sorted(glob.glob(os.path.join(vdir, "**", "*.sv*"), recursive=True)):
        src = open(f, errors="replace").read()
        m = re.search(r"\bclass\s+(\w+)\s+extends\s+uvm_test\b", src)
        if m and base is None:
            base = m.group(1)
        # the top module is the one that calls run_test()
        m = re.search(r"^\s*module\s+(\w+)(?:(?!^\s*endmodule).)*?\brun_test\s*\(", src, re.M | re.S)
        if m:
            top = m.group(1)
    # the base test usually starts no sequence: run a test derived from it,
    # preferring one named after the VIP (a shared MIPI package carries a
    # test per protocol)
    test = base
    if base:
        derived = []
        for f in sorted(glob.glob(os.path.join(vdir, "**", "*.sv*"), recursive=True)):
            derived += re.findall(r"\bclass\s+(\w+)\s+extends\s+%s\b" % base, open(f, errors="replace").read())
        stem = re.sub(r"[^a-z0-9]", "", vip.lower().replace("-uvm-vip", "").replace("-vip", ""))
        named = [t for t in derived if stem and stem in t.lower().replace("_", "")]
        test = (named or derived or [base])[0]
    return dict(top=top, files=[os.path.relpath(f, vdir) for f in pkg_order(files[1:])],
                incs=sorted({os.path.relpath(os.path.dirname(f), vdir) for f in allsv}),
                tests=[test] if test else [])

SUITES.update(memory_cov_suites())
SUITES.update(usb_suites())

def run(cmd, cwd, timeout):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired as e:
        out = e.stdout if isinstance(e.stdout, str) else ""
        return 124, out + "\nTIMEOUT"

def build(vip, suite, extra=()):
    """Verilate the VIP's UVM testbench; ``extra``: more verilator options
    (tools/coverage.py adds --coverage-user)."""
    vdir = os.path.join(VIPS, vip)
    work = os.path.join(WORK, vip)
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    cmd = [os.environ.get("VERILATOR", "verilator"), "--binary", "--timing",
           "-j", os.environ.get("UVM_JOBS", str(os.cpu_count() or 1)),
           "-Wno-fatal", "-Wno-lint", "-Wno-style", "--top-module", suite.get("top", "top_tb"),
           "-Mdir", os.path.join(work, "obj"), "+define+UVM_NO_DPI",
           "+incdir+" + UVM] + list(extra) + ["+incdir+" + os.path.join(vdir, d) for d in suite["incs"]] \
          + [os.path.join(UVM, "uvm_pkg.sv")] + [os.path.join(vdir, f) for f in suite["files"]]
    rc, out = run(cmd, work, 3600)
    with open(os.path.join(work, "build.log"), "w") as f:
        f.write(out)
    exe = os.path.join(work, "obj", "V" + suite.get("top", "top_tb"))
    if rc != 0 or not os.path.exists(exe):
        errs = [l for l in out.splitlines() if l.startswith("%Error")]
        return None, (errs[0] if errs else "verilator exit %d" % rc)[:300]
    return exe, ""

def classify(rc, out):
    errs = int((re.search(r'^UVM_ERROR\s*:\s*(\d+)', out, re.M) or [0, 0])[1])
    fatals = int((re.search(r'^UVM_FATAL\s*:\s*(\d+)', out, re.M) or [0, 0])[1])
    # warnings raised by the VIP itself (protocol checkers / SVA report with
    # `uvm_warning); uvm-core's own UVM_NO_DPI notices are not counted
    warns = [l for l in out.splitlines()
             if l.startswith("UVM_WARNING ") and not re.match(r'UVM_WARNING\s*:', l)
             and not l.startswith("UVM_WARNING uvm-core") and "/uvm-core/" not in l.split("@")[0]]
    m = re.search(r'^(?:RAL|SB|COV)_PASS checks=(\d+)', out, re.M)
    if rc == 0 and m and errs == 0 and fatals == 0 and not warns:
        return "PASS", int(m.group(1)), ""
    first = [l for l in out.splitlines() if l.startswith(("UVM_ERROR ", "UVM_FATAL "))
             and not re.match(r'UVM_(ERROR|FATAL)\s*:', l)] + warns
    detail = "rc=%d UVM_ERROR=%d UVM_FATAL=%d VIP_WARNINGS=%d" % (rc, errs, fatals, len(warns))
    if "TIMEOUT" in out:
        detail += " timeout"
    if "LOG_FLOOD" in out:
        detail += " log flood (>512 MB, killed)"
    if first:
        detail += ": " + first[0]
    return "FAIL", 0, detail[:300]

def run_to_file(cmd, cwd, timeout, log, keep=4 << 20, max_log=512 << 20):
    """Run with stdout/stderr to ``log`` (a checker can print millions of
    warnings; captured in memory that once took 9 GB) and return the first
    and last ``keep`` bytes of it."""
    if shutil.which("stdbuf"):
        # line-buffered, so a sim killed on timeout still leaves its log
        cmd = ["stdbuf", "-oL", "-eL"] + list(cmd)
    with open(log, "w") as f:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT)
        t0, rc = time.time(), None
        while rc is None:
            try:
                rc = p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                if time.time() - t0 > timeout:
                    p.kill(); p.wait(); rc = 124
                elif os.path.getsize(log) > max_log:
                    # a log flood fills the disk long before the timeout
                    p.kill(); p.wait(); rc = 125
    size = os.path.getsize(log)
    with open(log, errors="replace") as f:
        if size <= 2 * keep:
            out = f.read()
        else:
            head = f.read(keep)
            f.seek(size - keep)
            out = head + "\n...\n" + f.read()
    return rc, out + {124: "\nTIMEOUT", 125: "\nLOG_FLOOD: log exceeded %d MB, killed" % (max_log >> 20)}.get(rc, "")

def classify_smoke(rc, out):
    st, n, detail = classify(rc, out + "\nSB_PASS checks=0")
    if st == "PASS":
        if "UVM_FATAL :" not in out:
            return "FAIL", 0, "no UVM report summary"
        if re.search(r"\$finish at 0s", out):
            return "FAIL", 0, "finished at time 0: the test drove no traffic"
        return "PASS", 0, ""
    crash = [l for l in out.splitlines() if l.startswith("%Error")]
    if rc != 0 and crash:
        detail += ": " + crash[0]
    if rc == 0 and "UVM_FATAL :" in out and re.search(r"UVM_ERROR=0 UVM_FATAL=0 VIP_WARNINGS=[1-9]", detail):
        return "WARN", 0, detail
    return st, n, detail

def main_smoke(argv, tests_override, shard=lambda names: names, strict=False):
    names = shard(argv or sorted(d for d in os.listdir(VIPS) if d not in SUITES
                                 and os.path.isdir(os.path.join(VIPS, d))))
    rows, bad = [], 0
    for vip in names:
        suite = smoke_suite(vip)
        tests = tests_override or suite["tests"]
        if not tests:
            rows.append((vip, "", "NONE", 0, "no uvm_test class"))
            print("UVM_SMOKE_NONE %s" % vip)
            continue
        exe, err = build(vip, suite)
        for t in tests:
            if exe is None:
                st, detail = "ERROR", err
            else:
                log = os.path.join(WORK, vip, "run_%s.log" % t)
                rc, out = run_to_file([exe, "+UVM_TESTNAME=" + t], os.path.dirname(exe), 900, log)
                st, _, detail = classify_smoke(rc, out)
            rows.append((vip, t, st, 0, detail))
            bad += st not in (("PASS",) if strict else ("PASS", "WARN"))
            print("UVM_SMOKE_%s %s/%s%s" % (st, vip, t, (" -- " + detail) if detail else ""))
            sys.stdout.flush()
        shutil.rmtree(os.path.join(WORK, vip, "obj"), ignore_errors=True)
    if tests_override is None:
        # a run on some VIPs updates their rows in the existing report
        merged = {}
        if argv and os.path.exists(SMOKE_REPORT):
            with open(SMOKE_REPORT) as f:
                merged = {r[0]: r for r in list(csv.reader(f))[1:] if r}
        merged.update((r[0], list(r)) for r in rows)    # one row per VIP
        with open(SMOKE_REPORT, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["vip", "test", "result", "checks", "detail"])
            w.writerows(sorted(merged.values(), key=lambda r: r[0].lower()))
    return 1 if bad else 0

def take_shard(argv):
    """Strip ``--shard K/N`` from argv; return (argv, select) where select(names)
    keeps names[K::N] (the identity when no shard is given)."""
    if "--shard" not in argv:
        return argv, lambda names: names
    i = argv.index("--shard")
    k, n = (int(x) for x in argv[i + 1].split("/"))
    if not 0 <= k < n:
        raise SystemExit("--shard K/N needs 0 <= K < N, got %s" % argv[i + 1])
    return argv[:i] + argv[i + 2:], lambda names: list(names)[k::n]

def main(argv):
    argv, shard = take_shard(argv)
    tests_override = None
    if "--test" in argv:
        i = argv.index("--test")
        tests_override = argv[i + 1].split(",")   # NAME or NAME1,NAME2,...
        argv = argv[:i] + argv[i + 2:]
    if not os.path.exists(os.path.join(UVM, "uvm_pkg.sv")):
        print("ERROR: uvm-core not found at %s (set UVM_CORE)" % UVM, file=sys.stderr)
        return 2
    if "--smoke" in argv:
        return main_smoke([a for a in argv if a not in ("--smoke", "--strict")], tests_override, shard,
                          strict="--strict" in argv)
    names = shard(argv or sorted(SUITES))
    rows, bad = [], 0
    for vip in names:
        if vip not in SUITES:
            print("UVM_NONE %s" % vip)
            continue
        suite = SUITES[vip]
        exe, err = build(vip, suite)
        for t in tests_override or suite["tests"]:
            if exe is None:
                st, n, detail = "ERROR", 0, err
            else:
                rc, out = run([exe, "+UVM_TESTNAME=" + t], os.path.dirname(exe), 1800)
                with open(os.path.join(WORK, vip, "run_%s.log" % t), "w") as f:
                    f.write(out)
                st, n, detail = classify(rc, out)
            rows.append((vip, t, st, n, detail))
            bad += st != "PASS"
            print("UVM_%s %s/%s [checks=%d]%s" % (st, vip, t, n, (" -- " + detail) if detail else ""))
            sys.stdout.flush()
    if not argv and tests_override is None:
        with open(REPORT, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["vip", "test", "result", "checks", "detail"])
            w.writerows(rows)
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
