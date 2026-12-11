# LTI (Local Translation Interface) requester, the device side of a
# translation unit, on three channels with VALID / READY handshakes in this
# VIP:
#   LA  la_valid / la_ready, la_id, la_addr (52-bit VA), la_rw, la_ns   request
#   LR  lr_valid / lr_ready, lr_id, lr_resp, lr_paddr                    response
#   LC  lc_valid / lc_ready, lc_id                                      completion
# A requester sends LC once it is done with a successful translation; a
# faulting translation needs no LC. IDs are unique among translations still
# open (requested and not yet completed); responses come back in any order.
#
# tb/top_tb.sv lti_model (translation unit):
#   * 8 contexts: la_ready only while one is free (an LFSR adds wait states).
#   * a 64-page table of 4 KB pages at VA[17:12] (lti_pte in lti_defs.sv):
#     VA bits above 17 set or an invalid page give TRANSFAULT; a write to a
#     read-only page or a non-secure access to a secure page gives PERMFAULT;
#     otherwise OKAY with lr_paddr = {PPN, VA[11:0]} (lr_paddr 0 on a fault).
#   * a 4-entry TLB (round robin) of successful pages: a hit answers in 1-2
#     clocks, a miss (table walk) in 5-8, a fault in 3; the lowest ready
#     context is presented first, so responses overtake each other.
#   * lr_valid is held with its payload until lr_ready.
#   * err_valid / err_mask one clock after an LA with an ID still open (the
#     request is dropped, no response) [0] or an LC whose ID has no response
#     waiting for completion [1] (unknown, completed already, or before LR).

from _lib import wait_cb

DEFS = """
localparam bit [1:0] LTI_XL = 2'd0, LTI_BADLC = 2'd1,   // driven
                     LTI_EREP = 2'd2;                   // observed: an err_mask report
localparam bit [1:0] LTI_OKAY = 2'b00, LTI_TRANSFAULT = 2'b01, LTI_PERMFAULT = 2'b10;
localparam int LTI_CTX = 8;

// page table entry of page VA[17:12]: {valid, read-only, secure, PPN}
function automatic bit [42:0] lti_pte(bit [5:0] idx);
  bit [39:0] ppn = 40'hA_0000 + 40'(idx) * 40'h105;
  return {(idx % 7) != 3, (idx % 5) == 1, (idx % 11) == 2, ppn};
endfunction

// {lr_resp, lr_paddr} for a request
function automatic bit [53:0] lti_xlate(bit [51:0] va, bit rw, bit ns);
  bit [42:0] e = lti_pte(va[17:12]);
  if (va[51:18] != 0 || !e[42]) return {LTI_TRANSFAULT, 52'h0};
  if ((rw && e[41]) || (ns && e[40])) return {LTI_PERMFAULT, 52'h0};
  return {LTI_OKAY, e[39:0], va[11:0]};
endfunction

function automatic bit [31:0] lti_xs(bit [31:0] x);
  x ^= x << 13; x ^= x >> 17; x ^= x << 5;
  return x;
endfunction
"""

MODEL = """
module lti_model (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        la_valid,
  input  logic [7:0]  la_id,
  input  logic [51:0] la_addr,
  input  logic        la_rw,
  input  logic        la_ns,
  input  logic        lr_ready,
  input  logic        lc_valid,
  input  logic [7:0]  lc_id,
  output logic        la_ready,
  output logic        lr_valid,
  output logic [7:0]  lr_id,
  output logic [1:0]  lr_resp,
  output logic [51:0] lr_paddr,
  output logic        lc_ready,
  output logic        err_valid,
  output logic [1:0]  err_mask
);
  // context state: 0 free, 1 translating, 2 on LR, 3 waiting for LC
  logic [1:0]  c_st [0:7];
  logic [7:0]  c_id [0:7];
  logic [2:0]  c_tmr [0:7];
  logic [53:0] c_rp [0:7];
  logic [5:0]  tlb_pg [0:3];
  logic [3:0]  tlb_v;
  logic [1:0]  tlb_rr;
  logic [2:0]  lr_sel;
  logic [7:0]  lfsr;
  logic        free, dup, lcok, hit, found;
  logic [2:0]  f, g;
  logic [53:0] r;
  logic [42:0] e;

  function automatic logic [42:0] pte(input logic [5:0] idx);
    pte = {(idx % 7) != 3, (idx % 5) == 1, (idx % 11) == 2, 40'hA_0000 + {34'h0, idx} * 40'h105};
  endfunction

  always_comb begin
    free = 1'b0;
    for (int i = 0; i < 8; i++) if (c_st[i] == 2'd0) free = 1'b1;
  end
  assign la_ready = rst_n && free && (lfsr[1:0] != 2'b00);
  assign lc_ready = rst_n && !(lfsr[3] && lfsr[6]);

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < 8; i++) begin c_st[i] <= 2'd0; c_id[i] <= 8'h0; c_tmr[i] <= 3'd0; c_rp[i] <= 54'h0; end
      for (int i = 0; i < 4; i++) tlb_pg[i] <= 6'd0;
      tlb_v <= 4'h0; tlb_rr <= 2'd0; lr_sel <= 3'd0; lfsr <= 8'h5B;
      lr_valid <= 1'b0; lr_id <= 8'h0; lr_resp <= 2'b00; lr_paddr <= 52'h0;
      err_valid <= 1'b0; err_mask <= 2'b00;
    end else begin
      lfsr <= {lfsr[6:0], lfsr[7] ^ lfsr[5] ^ lfsr[4] ^ lfsr[3]};
      // ---- checks on the state at the start of the clock
      dup = 1'b0; lcok = 1'b0;
      for (int i = 0; i < 8; i++) begin
        if (la_valid && la_ready && c_st[i] != 2'd0 && c_id[i] == la_id) dup = 1'b1;
        if (lc_valid && lc_ready && c_st[i] == 2'd3 && c_id[i] == lc_id) begin lcok = 1'b1; c_st[i] <= 2'd0; end
      end
      err_valid <= dup || (lc_valid && lc_ready && !lcok);
      err_mask  <= {lc_valid && lc_ready && !lcok, dup};
      for (int i = 0; i < 8; i++) if (c_st[i] == 2'd1 && c_tmr[i] != 3'd0) c_tmr[i] <= c_tmr[i] - 3'd1;
      // ---- LR: hold until lr_ready, then the lowest ready context
      if (lr_valid && lr_ready) c_st[lr_sel] <= (lr_resp == 2'b00) ? 2'd3 : 2'd0;
      if (!lr_valid || lr_ready) begin
        found = 1'b0; g = 3'd0;
        for (int i = 7; i >= 0; i--) if (c_st[i] == 2'd1 && c_tmr[i] == 3'd0) begin found = 1'b1; g = i[2:0]; end
        lr_valid <= found;
        if (found) begin
          lr_sel <= g; c_st[g] <= 2'd2;
          lr_id <= c_id[g]; {lr_resp, lr_paddr} <= c_rp[g];
        end
      end
      // ---- LA: translate into the lowest free context
      if (la_valid && la_ready && !dup) begin
        f = 3'd0;
        for (int i = 7; i >= 0; i--) if (c_st[i] == 2'd0) f = i[2:0];
        e = pte(la_addr[17:12]);
        if (la_addr[51:18] != 34'h0 || !e[42]) r = {2'b01, 52'h0};
        else if ((la_rw && e[41]) || (la_ns && e[40])) r = {2'b10, 52'h0};
        else r = {2'b00, e[39:0], la_addr[11:0]};
        hit = 1'b0;
        for (int i = 0; i < 4; i++) if (tlb_v[i] && tlb_pg[i] == la_addr[17:12]) hit = 1'b1;
        c_st[f] <= 2'd1; c_id[f] <= la_id; c_rp[f] <= r;
        if (r[53:52] != 2'b00) c_tmr[f] <= 3'd2;
        else if (hit) c_tmr[f] <= {2'b0, lfsr[4]};
        else begin
          c_tmr[f] <= 3'd4 + {1'b0, lfsr[5], lfsr[2]};
          tlb_pg[tlb_rr] <= la_addr[17:12]; tlb_v[tlb_rr] <= 1'b1; tlb_rr <= tlb_rr + 2'd1;
        end
      end
    end
  end
endmodule
"""

SVA = """
assert property (@(posedge clk) disable iff (!rst_n) !$isunknown({la_ready, lr_valid, lc_ready, err_valid}))
  else $error("LTI: X on la_ready / lr_valid / lc_ready / err_valid");
assert property (@(posedge clk) disable iff (!rst_n) !$isunknown({la_valid, lr_ready, lc_valid}))
  else $error("LTI: X on la_valid / lr_ready / lc_valid");
assert property (@(posedge clk) disable iff (!rst_n) la_valid |-> !$isunknown({la_id, la_addr, la_rw, la_ns}))
  else $error("LTI: X on the LA payload");
assert property (@(posedge clk) disable iff (!rst_n) lr_valid |-> !$isunknown({lr_id, lr_resp, lr_paddr}))
  else $error("LTI: X on the LR payload");
// requester: LA and LC held until accepted
assert property (@(posedge clk) disable iff (!rst_n) la_valid && !la_ready |=> la_valid && $stable({la_id, la_addr, la_rw, la_ns}))
  else $error("LTI: LA request changed or dropped before la_ready");
assert property (@(posedge clk) disable iff (!rst_n) lc_valid && !lc_ready |=> lc_valid && $stable(lc_id))
  else $error("LTI: LC completion changed or dropped before lc_ready");
// translation unit: LR held until accepted, well-formed
assert property (@(posedge clk) disable iff (!rst_n) lr_valid && !lr_ready |=> lr_valid && $stable({lr_id, lr_resp, lr_paddr}))
  else $error("LTI: LR response changed or dropped before lr_ready");
assert property (@(posedge clk) disable iff (!rst_n) lr_valid |-> lr_resp != 2'b11)
  else $error("LTI: reserved LR response");
assert property (@(posedge clk) disable iff (!rst_n) lr_valid && lr_resp != 2'b00 |-> lr_paddr == 52'h0)
  else $error("LTI: physical address on a fault");
assert property (@(posedge clk) disable iff (!rst_n) err_valid |-> err_mask != 2'b00)
  else $error("LTI: err_valid with an empty mask");
cover property (@(posedge clk) disable iff (!rst_n) lr_valid && !lr_ready ##1 lr_valid && lr_ready);
cover property (@(posedge clk) disable iff (!rst_n) la_valid && !la_ready [*4]);
cover property (@(posedge clk) disable iff (!rst_n) lr_valid && lr_ready && lr_resp == 2'b10);
cover property (@(posedge clk) disable iff (!rst_n) la_valid && la_ready && lc_valid && lc_ready);
cover property (@(posedge clk) disable iff (!rst_n) err_valid && err_mask[1]);
"""

SMOKE = """
int checks = 0;
int fails  = 0;

logic clk = 1'b0;
logic rst_n = 1'b0;
logic        la_valid = 0, la_rw = 0, la_ns = 0, lr_ready = 1, lc_valid = 0;
logic [7:0]  la_id = 0, lc_id = 0;
logic [51:0] la_addr = 0;
wire         la_ready, lr_valid, lc_ready, err_valid;
wire  [7:0]  lr_id;
wire  [1:0]  lr_resp, err_mask;
wire  [51:0] lr_paddr;

always #5 clk = ~clk;

lti_model u_dut (.clk(clk), .rst_n(rst_n), .la_valid(la_valid), .la_id(la_id), .la_addr(la_addr), .la_rw(la_rw),
                 .la_ns(la_ns), .lr_ready(lr_ready), .lc_valid(lc_valid), .lc_id(lc_id), .la_ready(la_ready),
                 .lr_valid(lr_valid), .lr_id(lr_id), .lr_resp(lr_resp), .lr_paddr(lr_paddr), .lc_ready(lc_ready),
                 .err_valid(err_valid), .err_mask(err_mask));

task automatic chk(input bit ok, input string msg);
  checks++;
  if (!ok) begin fails++; $display("  [FAIL] %s", msg); end
endtask

// LR log (one entry per handshake) and the clock of each LA acceptance
logic [7:0]  r_id [0:255];
logic [1:0]  r_rs [0:255];
logic [51:0] r_pa [0:255];
int          r_lat [0:255];
int a_cyc [0:255];
int cyc = 0, nr = 0, nwait = 0, nlcw = 0, nhold = 0, hold_bad = 0;
logic [7:0] emask = 0;
int ne = 0;
logic lrv_p = 0, lrr_p = 0;
logic [61:0] lr_p = 0;
always @(posedge clk) begin
  cyc++;
  if (la_valid && la_ready) a_cyc[la_id] = cyc;
  if (la_valid && !la_ready) nwait++;
  if (lc_valid && !lc_ready) nlcw++;
  if (lr_valid && lr_ready) begin
    r_id[nr % 256] = lr_id; r_rs[nr % 256] = lr_resp; r_pa[nr % 256] = lr_paddr; r_lat[nr % 256] = cyc - a_cyc[lr_id]; nr++;
  end
  if (lrv_p && !lrr_p) begin nhold++; if (!lr_valid || {lr_id, lr_resp, lr_paddr} !== lr_p) hold_bad++; end
  lrv_p = lr_valid; lrr_p = lr_ready; lr_p = {lr_id, lr_resp, lr_paddr};
  if (err_valid) begin emask = emask | err_mask; ne++; end
end

task automatic idle(input int n); repeat (n) @(negedge clk); endtask
task automatic req(input logic [7:0] id, input logic [51:0] va, input bit rw, input bit ns);
  bit acc;
  la_valid = 1; la_id = id; la_addr = va; la_rw = rw; la_ns = ns;
  do begin @(posedge clk); acc = la_ready; @(negedge clk); end while (!acc);
  la_valid = 0;
endtask
task automatic comp(input logic [7:0] id);
  bit acc;
  lc_valid = 1; lc_id = id;
  do begin @(posedge clk); acc = lc_ready; @(negedge clk); end while (!acc);
  lc_valid = 0;
endtask
// wait until n responses since r0 have arrived
int r0;
task automatic wr(input int n);
  int to = 0;
  while (nr < r0 + n && to < 200) begin @(negedge clk); to++; end
endtask
function automatic logic [51:0] pa(input logic [5:0] idx, input logic [11:0] off);
  pa = {40'hA_0000 + {34'h0, idx} * 40'h105, off};
endfunction
function automatic bit rsp(input int k, input logic [7:0] id, input logic [1:0] rs, input logic [51:0] p);
  rsp = r_id[(r0 + k) % 256] == id && r_rs[(r0 + k) % 256] == rs && r_pa[(r0 + k) % 256] == p;
endfunction
int l1, l2;

initial begin
  idle(3);
  chk(!la_ready && !lr_valid && !lc_ready && !err_valid, "idle in reset");
  @(negedge clk); rst_n = 1; idle(2);

  // ---- OKAY: miss, then a hit on the same page is faster
  r0 = nr;
  req(8'h01, 52'h0_0123, 0, 1); wr(1);
  comp(8'h01);
  req(8'h02, 52'h0_0FFC, 1, 1); wr(2);
  comp(8'h02);
  chk(rsp(0, 8'h01, 2'b00, pa(0, 12'h123)) && rsp(1, 8'h02, 2'b00, pa(0, 12'hFFC)), "page 0: VA[11:0] kept, PPN from the table");
  l1 = r_lat[r0 % 256]; l2 = r_lat[(r0 + 1) % 256];
  chk(l1 >= 6 && l1 <= 9 && l2 >= 2 && l2 <= 3, $sformatf("TLB miss %0d clocks, hit %0d", l1, l2));
  // ---- permissions and faults
  r0 = nr;
  req(8'h10, 52'h0_1004, 1, 0); wr(1);            // page 1 read-only: write
  req(8'h11, 52'h0_1008, 0, 0); wr(2); comp(8'h11);
  req(8'h12, 52'h0_2010, 0, 1); wr(3);            // page 2 secure: non-secure access
  req(8'h13, 52'h0_2020, 1, 0); wr(4); comp(8'h13);
  req(8'h14, 52'h0_3000, 0, 0); wr(5);            // page 3 invalid
  req(8'h15, 52'h4_0000, 0, 0); wr(6);            // VA bit 18
  req(8'h16, 52'h8_0000_0000_0000, 0, 0); wr(7);  // VA bit 51
  req(8'h17, 52'h3_F0AB, 1, 1); wr(8); comp(8'h17); // page 63
  req(8'h18, 52'h0_A000, 0, 0); wr(9);            // page 10 invalid (10 % 7 == 3)
  req(8'h19, 52'h0_B000, 0, 0); wr(10); comp(8'h19); // page 11 valid
  chk(rsp(0, 8'h10, 2'b10, 0) && rsp(1, 8'h11, 2'b00, pa(1, 12'h008)), "read-only page: write PERMFAULT, read OKAY");
  chk(rsp(2, 8'h12, 2'b10, 0) && rsp(3, 8'h13, 2'b00, pa(2, 12'h020)), "secure page: non-secure PERMFAULT, secure OKAY");
  chk(rsp(4, 8'h14, 2'b01, 0), "invalid page: TRANSFAULT");
  chk(rsp(5, 8'h15, 2'b01, 0) && rsp(6, 8'h16, 2'b01, 0), "VA above the table: TRANSFAULT");
  chk(rsp(7, 8'h17, 2'b00, pa(63, 12'h0AB)), "page 63");
  chk(rsp(8, 8'h18, 2'b01, 0) && rsp(9, 8'h19, 2'b00, pa(11, 12'h000)), "pages 10 and 11");
  chk(r_lat[(r0 + 4) % 256] == 4, $sformatf("fault latency %0d", r_lat[(r0 + 4) % 256]));
  chk(ne == 0, "no protocol error so far");
  // ---- a faulting ID is free again at once
  r0 = nr;
  req(8'h14, 52'h0_3004, 0, 0); wr(1);
  chk(rsp(0, 8'h14, 2'b01, 0) && ne == 0, "ID of a fault reused without LC");

  // ---- out of order: a miss overtaken by a hit
  r0 = nr;
  req(8'h20, 52'h0_9000, 0, 0);                    // page 9: miss
  req(8'h21, 52'h0_2040, 0, 0);                    // page 2: hit
  wr(2);
  chk(rsp(0, 8'h21, 2'b00, pa(2, 12'h040)) && rsp(1, 8'h20, 2'b00, pa(9, 12'h000)), "hit answered before the earlier miss");
  comp(8'h21); comp(8'h20);
  // ---- TLB holds four pages, round robin
  r0 = nr;
  req(8'h30, 52'h0_4000, 0, 0); wr(1); comp(8'h30);   // pages 4, 5, 6, 8: misses filling the TLB
  req(8'h31, 52'h0_5000, 0, 0); wr(2); comp(8'h31);
  req(8'h32, 52'h0_6000, 0, 0); wr(3); comp(8'h32);
  req(8'h33, 52'h0_8000, 0, 0); wr(4); comp(8'h33);
  req(8'h34, 52'h0_5000, 0, 0); wr(5); comp(8'h34);   // page 5: hit
  req(8'h35, 52'h0_C000, 0, 0); wr(6); comp(8'h35);   // page 12: miss, evicts page 4
  req(8'h36, 52'h0_4000, 0, 0); wr(7); comp(8'h36);   // page 4: miss, evicts page 5
  req(8'h37, 52'h0_8000, 0, 0); wr(8); comp(8'h37);   // page 8: hit
  chk(r_lat[(r0 + 4) % 256] <= 3 && r_lat[(r0 + 5) % 256] >= 6 && r_lat[(r0 + 6) % 256] >= 6 && r_lat[(r0 + 7) % 256] <= 3,
      $sformatf("TLB round robin: %0d %0d %0d %0d", r_lat[(r0 + 4) % 256], r_lat[(r0 + 5) % 256], r_lat[(r0 + 6) % 256], r_lat[(r0 + 7) % 256]));

  // ---- eight contexts: the ninth request waits for an LC
  r0 = nr;
  lr_ready = 0;                                      // all eight ready together: LR by context
  for (int i = 0; i < 8; i++) req(8'h40 + i, 52'h0_0100 + 8 * i, 0, 0);
  idle(12);
  lr_ready = 1;
  wr(8);
  begin
    bit [63:0] ord;
    for (int k = 0; k < 8; k++) ord[8 * k +: 8] = r_id[(r0 + k) % 256];
    chk(ord == 64'h4746454443424041, $sformatf("response order of the eight %016h", ord));
  end
  idle(2);
  chk(!la_ready, "all contexts open: la_ready low");
  la_valid = 1; la_id = 8'h48; la_addr = 52'h0_0200; la_rw = 0; la_ns = 0;
  idle(6);
  chk(!la_ready && la_valid, "ninth request held");
  comp(8'h40);                                       // frees context 0
  wr(9);
  la_valid = 0;
  chk(r_id[(r0 + 8) % 256] == 8'h48, "ninth request served after an LC");
  for (int i = 1; i < 8; i++) comp(8'h40 + i);
  comp(8'h48);
  chk(ne == 0, "every LC matched");

  // ---- LA with an ID still open: dropped, reported
  r0 = nr; emask = 0;
  req(8'h50, 52'h0_0300, 0, 0); wr(1);
  req(8'h50, 52'h0_0400, 0, 0);
  idle(3);
  req(8'h50, 52'h0_0500, 0, 0);                      // again, at another LFSR phase
  idle(12);
  chk(nr == r0 + 1 && emask == 8'h01 && ne == 2, "duplicate ID: no response, mask 01");
  comp(8'h50);
  chk(ne == 2, "the open translation still completes");
  // ---- bad completions
  emask = 0;
  comp(8'h50);                                       // twice
  idle(1); chk(emask == 8'h02 && ne == 3, "second LC for an ID");
  comp(8'h99);                                       // never requested
  idle(1); chk(ne == 4, "LC for an unknown ID");
  r0 = nr;
  req(8'h51, 52'h0_3000, 0, 0); wr(1);
  comp(8'h51);                                       // after a fault
  idle(1); chk(ne == 5, "LC after a fault");
  r0 = nr;
  req(8'h52, 52'h0_7700, 0, 0);                      // page 7: miss
  comp(8'h52);                                       // before LR
  idle(1); chk(ne == 6 && emask == 8'h02, "LC before the response");
  wr(1); comp(8'h52);
  idle(1); chk(ne == 6 && rsp(0, 8'h52, 2'b00, pa(7, 12'h700)), "the translation completes normally afterwards");

  // ---- LR held while lr_ready is low
  r0 = nr;
  lr_ready = 0;
  req(8'h60, 52'h0_0010, 0, 0);
  req(8'h61, 52'h0_0020, 0, 0);
  idle(8);
  chk(nr == r0 && lr_valid, "lr_ready low: response waits");
  lr_ready = 1; wr(2);
  lr_ready = 1;
  chk(nhold >= 7 && hold_bad == 0, $sformatf("LR held stable for %0d clocks", nhold));
  comp(8'h60); comp(8'h61);
  // ---- burst with random lr_ready
  r0 = nr;
  fork
    begin for (int i = 0; i < 24; i++) begin @(negedge clk); lr_ready = (i % 3 != 0); end lr_ready = 1; end
    begin for (int i = 0; i < 6; i++) req(8'h70 + i, {40'h0, 6'(i * 9), 6'(i)}, i[0], 0); end
  join
  wr(6);
  begin
    bit ok = 1;
    for (int i = 0; i < 6; i++) begin
      bit seen = 0;
      for (int k = 0; k < 6; k++)
        if (r_id[(r0 + k) % 256] == 8'h70 + i) seen = 1;
      if (!seen) ok = 0;
    end
    chk(ok && nr == r0 + 6, "six responses under back-pressure");
  end
  for (int k = 0; k < 6; k++) if (r_rs[(r0 + k) % 256] == 2'b00) comp(r_id[(r0 + k) % 256]);
  chk(ne == 6 && hold_bad == 0, "no error in the burst");
  chk(nwait == 26 && nlcw == 11, $sformatf("golden: LA waits %0d, LC waits %0d", nwait, nlcw));

  // ---- reset with translations open
  req(8'h80, 52'h0_0000, 0, 0);
  @(negedge clk); rst_n = 0; idle(2);
  chk(!lr_valid && !la_ready && !err_valid, "reset clears the unit");
  rst_n = 1; idle(2);
  ne = 0; emask = 0;
  comp(8'h80);
  idle(1); chk(ne == 1 && emask == 8'h02, "reset closed every context");
  r0 = nr;
  req(8'h80, 52'h0_0008, 0, 0); wr(1);
  chk(r_lat[r0 % 256] >= 6, "TLB empty after reset");
  // ---- read-only pages are the ones with index % 5 == 1
  r0 = nr;
  req(8'h81, 52'h0_6010, 1, 0); wr(1);              // page 6: read-only
  req(8'h82, 52'h0_7010, 1, 0); wr(2); comp(8'h82); // page 7: writable
  chk(rsp(0, 8'h81, 2'b10, 0) && rsp(1, 8'h82, 2'b00, pa(7, 12'h010)), "page 6 write PERMFAULT, page 7 write OKAY");

  if (fails == 0) $display("FUNC_PASS checks=%0d", checks);
  else            $display("FUNC_FAIL checks=%0d fails=%0d", checks, fails);
  $finish;
end

initial begin
  #500000;
  $display("FUNC_FAIL timeout");
  $finish;
end
"""

SPEC = dict(
    vip="LTI-VIP", p="lti", P="LTI", dir="lti", family="Interconnect",
    desc="LTI requester VIP: translation requests (LA), out-of-order responses (LR) and completions (LC) with "
         "unique open IDs, against a translation unit with 8 contexts, a 64-page table, a TLB and fault checks.",
    about="""
The DUT model is a translation unit with 8 contexts. It looks up 4 KB pages in a
64-entry table (VA[17:12]), answers TRANSFAULT for invalid pages or VAs above
the table and PERMFAULT for a write to a read-only page or a non-secure access
to a secure page, and otherwise returns the physical address. A 4-entry TLB
makes repeated pages faster than table walks, so responses overtake each
other; LR is held until lr_ready. A successful translation keeps its context
until the requester's LC. A request with an ID still open and an LC with no
response waiting for completion are reported on err_mask. Handshakes are
VALID / READY in this VIP.

The driver keeps the open IDs, sends requests, takes responses with a random
lr_ready and completes successful ones after a per-item delay; it can reuse an
open ID, complete twice or complete an unknown ID on purpose. The monitor pairs
LR with its request by ID and reports every clock with an error; the
scoreboard predicts the response and physical address of each translation and
each error report.""",
    timeout=400,
    ports=[
        ("in", "logic", "la_valid"), ("in", "logic [7:0]", "la_id"), ("in", "logic [51:0]", "la_addr"),
        ("in", "logic", "la_rw"), ("in", "logic", "la_ns"), ("in", "logic", "lr_ready"),
        ("in", "logic", "lc_valid"), ("in", "logic [7:0]", "lc_id"),
        ("out", "logic", "la_ready"), ("out", "logic", "lr_valid"), ("out", "logic [7:0]", "lr_id"),
        ("out", "logic [1:0]", "lr_resp"), ("out", "logic [51:0]", "lr_paddr"), ("out", "logic", "lc_ready"),
        ("out", "logic", "err_valid"), ("out", "logic [1:0]", "err_mask"),
    ],
    defs=DEFS,
    cfg="""int unsigned lr_ready_pct = 75;   // probability of lr_ready each clock""",
    fields=[
        ("bit [1:0]", "kind", "req", "norand"),
        ("bit [7:0]", "id", "req", "norand"),
        ("bit [51:0]", "addr", "req", "norand"),
        ("bit", "rw", "req", "norand"),
        ("bit", "ns", "req", "norand"),
        ("bit", "e_dup", "req", "norand"),       # EREP: LA with an open ID in the clock reported
        ("bit", "e_lcbad", "req", "norand"),     # EREP: LC with no response waiting
        ("bit [1:0]", "resp", "rsp"),
        ("bit [51:0]", "paddr", "rsp"),
        ("bit [1:0]", "mask", "rsp"),            # EREP: err_mask
        ("bit [31:0]", "seed", "info", "rand"),
        ("bit", "dup", "info"),                  # reuse an open ID on purpose
        ("bit", "dbl", "info"),                  # complete twice
        ("bit [4:0]", "lc_dly", "info"),         # clocks from LR to LC
        ("bit [2:0]", "gap", "info"),
        ("int unsigned", "lat", "info"),         # monitor: clocks from LA to LR
    ],
    constraints="""
constraint c_seed { seed != 0; }
""",
    tr_functions="""
// the item is built from seed (Verilator can return solutions that break constraints)
function void post_randomize();
  bit [31:0] x = lti_xs(seed | 32'h1);
  int unsigned r = x % 100;
  kind = (r < 4) ? LTI_BADLC : LTI_XL;
  x = lti_xs(x);
  r = x % 100;
  addr = {34'h0, 6'(x >> 8), 12'(x >> 16)};
  if (r < 8) addr[18 + x[29:25] % 34] = 1'b1;     // above the table
  else if (r < 60) addr[17:12] = 6'(x[31:30]);     // a few hot pages: TLB hits
  x = lti_xs(x);
  rw = x[0]; ns = x[1];
  dup = (x[9:5] == 5'd0); dbl = (x[14:10] == 5'd1);
  lc_dly = (x[17:15] == 3'd0) ? 5'(20 + x[19:18]) : 5'(x[22:20]);
  gap = (x[24:23] == 2'd0) ? x[27:25] : 3'd0;
  id = x[31:24];
endfunction
""",
    drv_rsp=False,
    drv_ap_manual=True,
    drv_desc="requester: unique open IDs, LA requests, LR taken with a random lr_ready, LC after a delay; "
             "publishes each translation when its response arrives",
    drv_members="""lti_transaction pend [int];       // requests waiting for LR, by ID
bit outst [256];                  // ID open: requested, not completed
bit resv [256];                   // ID with a second (bad) LC still queued
time freed_at [256] = '{default: 0};  // time is 4-state: X (never equal to $time) unless set
int lcq_id[$];                    // LC queue: ID (-1: pick an unused one), due clock, bad on purpose
longint lcq_due[$];
bit lcq_bad[$];
longint cyc = 0;
bit lc_act = 0, lc_cur_bad = 0;
int lc_cur = 0;""",
    drv_tasks="""
function void push_lc(int id, longint due, bit bad);
  lcq_id.push_back(id); lcq_due.push_back(due); lcq_bad.push_back(bad);
endfunction

function void free_id(int id);
  outst[id] = 0; freed_at[id] = $time;
endfunction

// an ID that is neither open, nor freed in this clock, nor reserved
function int unused_id(int from);
  int id = from % 256;
  for (int k = 0; k < 256; k++) begin
    if (!outst[id] && !resv[id] && freed_at[id] != $time) return id;
    id = (id + 1) % 256;
  end
  return -1;
endfunction""",
    drv_bg="""
// LR: random lr_ready; a response completes the item and queues its LC
forever begin
  @(vif.drv_cb);
  cyc++;
  if (vif.drv_cb.lr_valid === 1'b1 && vif.drv_cb.lr_ready === 1'b1) begin
    int id = vif.drv_cb.lr_id;
    if (!pend.exists(id)) `uvm_error("DRV", $sformatf("LTI response for ID 0x%0h with no request", id))
    else begin
      lti_transaction t = pend[id];
      pend.delete(id);
      t.resp = vif.drv_cb.lr_resp; t.paddr = vif.drv_cb.lr_paddr;
      ap.write(t);
      if (t.resp == LTI_OKAY) begin
        push_lc(id, cyc + t.lc_dly, 0);
        if (t.dbl) begin resv[id] = 1; push_lc(id, cyc + t.lc_dly + 1, 1); end
      end else free_id(id);
    end
  end
  vif.drv_cb.lr_ready <= ($urandom_range(99) < cfg.lr_ready_pct);
end
// LC: one completion at a time, in queue order
forever begin
  @(vif.drv_cb);
  if (lc_act && vif.drv_cb.lc_ready === 1'b1) begin
    if (!lc_cur_bad) free_id(lc_cur);
    else if (resv[lc_cur]) resv[lc_cur] = 0;
    lc_act = 0;
  end
  if (!lc_act && lcq_id.size() != 0 && lcq_due[0] <= cyc) begin
    int id = lcq_id.pop_front();
    void'(lcq_due.pop_front());
    lc_cur_bad = lcq_bad.pop_front();
    if (id < 0) id = unused_id($urandom_range(255));
    lc_cur = id; lc_act = 1;
    vif.drv_cb.lc_valid <= 1'b1; vif.drv_cb.lc_id <= 8'(id);
  end else if (!lc_act) vif.drv_cb.lc_valid <= 1'b0;
end""",
    drv_idle="""
vif.drv_cb.la_valid <= 1'b0; vif.drv_cb.la_id <= '0; vif.drv_cb.la_addr <= '0; vif.drv_cb.la_rw <= 1'b0;
vif.drv_cb.la_ns <= 1'b0; vif.drv_cb.lr_ready <= 1'b1; vif.drv_cb.lc_valid <= 1'b0; vif.drv_cb.lc_id <= '0;
""",
    drv_item="""
if (t.kind == LTI_BADLC) begin
  push_lc(-1, cyc, 1);
end else begin
  int id = -1;
  bit dup = 0;
  if (t.gap != 0) repeat (t.gap) @(vif.drv_cb);
  if (t.dup) foreach (outst[i]) if (outst[i] && id < 0) id = i;
  dup = (id >= 0);
  if (!dup) begin
    int to = 0;
    id = unused_id(t.id);
    while (id < 0 && to < cfg.timeout_cycles) begin @(vif.drv_cb); id = unused_id(t.id); to++; end
    outst[id] = 1; pend[id] = t;
  end
  t.id = 8'(id);
  vif.drv_cb.la_valid <= 1'b1; vif.drv_cb.la_id <= t.id; vif.drv_cb.la_addr <= t.addr;
  vif.drv_cb.la_rw <= t.rw; vif.drv_cb.la_ns <= t.ns;
""" + "\n".join("  " + l for l in wait_cb("vif.drv_cb.la_ready === 1'b1", "LTI la_ready").splitlines()) + """
  vif.drv_cb.la_valid <= 1'b0;
  // a reused ID that was freed before this clock is a normal request after all
  if (dup && !outst[id] && freed_at[id] != $time) begin outst[id] = 1; pend[id] = t; end
end
""",
    mon_desc="translations from LA to LR (paired by ID), and every clock with an error report",
    mon_members="""lti_transaction xl [int];    // requests waiting for LR, by ID
bit [1:0] st [256];          // 0 closed, 1 waiting for LR, 3 waiting for LC
longint cyc = 0;
bit p_ok = 0, p_dup = 0, p_lcbad = 0;""",
    mon_run="""
forever begin
  @(vif.mon_cb);
  cyc++;
  if (vif.mon_cb.rst_n !== 1'b1) begin xl.delete(); foreach (st[i]) st[i] = 0; p_ok = 0; continue; end
  // ---- error port: reports the clock before
  if (p_ok && (p_dup || p_lcbad || vif.mon_cb.err_valid)) begin
    lti_transaction e = lti_transaction::type_id::create("t");
    e.kind = LTI_EREP; e.e_dup = p_dup; e.e_lcbad = p_lcbad;
    e.mask = vif.mon_cb.err_valid ? vif.mon_cb.err_mask : 2'b00;
    publish(e);
  end
  begin
    bit la = vif.mon_cb.la_valid && vif.mon_cb.la_ready;
    bit lr = vif.mon_cb.lr_valid && vif.mon_cb.lr_ready;
    bit lc = vif.mon_cb.lc_valid && vif.mon_cb.lc_ready;
    int aid = vif.mon_cb.la_id, rid = vif.mon_cb.lr_id, cid = vif.mon_cb.lc_id;
    // checks on the state at the start of the clock
    p_ok = 1;
    p_dup = la && st[aid] != 0;
    p_lcbad = lc && st[cid] != 3;
    if (lr) begin
      if (st[rid] != 1 || !xl.exists(rid)) `uvm_error("MON", $sformatf("LTI response for ID 0x%0h not waiting for one", rid))
      else begin
        lti_transaction t = xl[rid];
        xl.delete(rid);
        t.resp = vif.mon_cb.lr_resp; t.paddr = vif.mon_cb.lr_paddr; t.lat = int'(cyc - longint'(t.lat));
        st[rid] = (t.resp == LTI_OKAY) ? 2'd3 : 2'd0;
        publish(t);
      end
    end
    if (lc && !p_lcbad) st[cid] = 0;
    if (la && !p_dup) begin
      lti_transaction t = lti_transaction::type_id::create("t");
      t.kind = LTI_XL; t.id = vif.mon_cb.la_id; t.addr = vif.mon_cb.la_addr; t.rw = vif.mon_cb.la_rw;
      t.ns = vif.mon_cb.la_ns; t.lat = int'(cyc);
      xl[aid] = t; st[aid] = 1;
    end
  end
end
""",
    predict="""
if (t.kind == LTI_XL) {t.resp, t.paddr} = lti_xlate(t.addr, t.rw, t.ns);
else if (t.kind == LTI_EREP) t.mask = {t.e_lcbad, t.e_dup};
""",
    pair_skip="t.kind != LTI_XL",
    checks="""
if (t.kind == LTI_XL && t.lat > 40) fail(t, $sformatf("translation took %0d clocks", t.lat));
""",
    coverage="""
cp_kind  : coverpoint tr.kind { bins xl = {LTI_XL}; bins erep = {LTI_EREP}; }
cp_resp  : coverpoint tr.resp iff (tr.kind == LTI_XL) { bins okay = {LTI_OKAY}; bins trans = {LTI_TRANSFAULT};
                                                       bins perm = {LTI_PERMFAULT}; }
cp_rwns  : coverpoint {tr.rw, tr.ns} iff (tr.kind == LTI_XL) { bins rd_s = {2'b00}; bins rd_ns = {2'b01};
                                                               bins wr_s = {2'b10}; bins wr_ns = {2'b11}; }
cp_range : coverpoint (tr.addr[51:18] != 0) iff (tr.kind == LTI_XL) { bins in_table = {0}; bins above = {1}; }
cp_lat   : coverpoint tr.lat iff (tr.kind == LTI_XL && tr.resp == LTI_OKAY) { bins hit = {[1:3]}; bins walk = {[4:9]};
                                                                            bins queued = {[10:$]}; }
cp_err   : coverpoint tr.mask iff (tr.kind == LTI_EREP) { bins dup = {2'b01}; bins lc = {2'b10}; }
""",
    directed="""
// every page attribute, both access kinds, the table edges
for (int i = 0; i < 12; i++) begin
  t = item(); t.addr = {34'h0, 6'(i), 12'(i * 52)}; t.rw = i[0]; t.ns = i[1]; t.id = 8'(i); t.lc_dly = 5'(i % 4); send(t);
end
t = item(); t.addr = 52'h0_3_F_FFF; t.id = 8'h20; send(t);
t = item(); t.addr = 52'h4_0000; t.id = 8'h21; send(t);
t = item(); t.addr = 52'h8_0000_0000_0000; t.id = 8'h22; send(t);
t = item(); t.addr = 52'h0_1000; t.rw = 1; t.ns = 0; t.id = 8'h23; send(t);   // read-only page: write
t = item(); t.addr = 52'h0_2000; t.rw = 0; t.ns = 1; t.id = 8'h24; send(t);   // secure page: non-secure
t = item(); t.addr = 52'h0_2000; t.rw = 1; t.ns = 0; t.id = 8'h25; send(t);
// all contexts open (long LC delay), then hits and misses that overtake each other
for (int i = 0; i < 10; i++) begin t = item(); t.addr = {34'h0, 6'(i % 2 ? 0 : 20 + i), 12'h0}; t.id = 8'h30 + i; t.lc_dly = 22; send(t); end
// reused open ID, double completion, unknown completion
t = item(); t.addr = 52'h0_0100; t.id = 8'h40; t.lc_dly = 20; send(t);
t = item(); t.addr = 52'h0_0200; t.dup = 1; send(t);
t = item(); t.addr = 52'h0_0300; t.id = 8'h41; t.dbl = 1; send(t);
t = item(); t.kind = LTI_BADLC; send(t);
t = item(); t.addr = 52'h0_3000; t.id = 8'h42; t.dbl = 1; send(t);          // fault: no LC at all
""",
    drain_ns=4000,
    model=MODEL,
    sva=SVA,
    smoke=SMOKE,
)
