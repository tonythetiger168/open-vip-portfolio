# CXS (CCIX / CXL Stream interface) transmitter on a 64-bit CXSDATA with two
# 32-bit slots per flit, so up to two packet starts and two packet ends share
# one flit:
#   CXSVALID / CXSDATA / CXSCNTL / CXSLAST     flits, transmitter to receiver
#   CXSCRDGNT / CXSCRDRTN                      credits: the receiver grants one per
#                                              clock, a flit uses one, the
#                                              transmitter returns unused ones
#   CXSACTIVEREQ / CXSACTIVEACK                link activation:
#                                              STOP (0 0) -> ACTIVATE (1 0) ->
#                                              RUN (1 1) -> DEACTIVATE (0 1)
#   CXSDEACTHINT                               receiver hint to deactivate
# CXSCNTL layout of this VIP (the field positions are the VIP's own choice
# for a 2-slot flit; the spec leaves them to the configuration):
#   [0] START0  [1] START1  [2] START0PTR (slot of START0)
#   [3] END0    [4] END1    [5] END0PTR   (slot of END0)
#   [6] END0ERR [7] END1ERR (the packet ending there is in error)
# START1 / END1 are always slot 1 and need START0 / END0 in slot 0; a pointer
# or error bit without its START / END bit is malformed. In one slot a START
# comes before an END (a one-slot packet), so the END of a packet and the
# START of the next sit in different slots.
#
# tb/top_tb.sv cxs_model (receiver):
#   * link: CXSACTIVEACK rises 1-4 clocks after CXSACTIVEREQ (LFSR); after
#     CXSACTIVEREQ falls it stays high until every credit is back (unused
#     ones on CXSCRDRTN). Flits are accepted in RUN and DEACTIVATE.
#   * credits: granted in RUN only, at most 8 outstanding, and only while the
#     32-entry output FIFO has room for three entries per credit out.
#   * packets: words go out cut-through on a word port pk_valid / pk_sop /
#     pk_eop / pk_err / pk_data; END0ERR / END1ERR set pk_err on the last
#     word. A START while a packet is open ends the open one with an abort
#     marker (pk_abort + pk_eop + pk_err, no data); the 17th word of a packet
#     ends it with a marker and the rest up to its END is dropped.
#   * CXSDEACTHINT after 24 idle clocks in RUN, until a flit or the request drops.
#   * err_valid / err_mask one clock after a clock with any of: a flit without
#     a credit, a flit or credit return outside RUN / DEACTIVATE, malformed
#     CXSCNTL, START while open, END with no packet, a packet over 16 words,
#     a credit return with no credit held, CXSLAST with a packet still open.
#     Flits without a credit, outside the link or with malformed CXSCNTL are
#     dropped (a malformed one still uses its credit).
from _lib import wait_cb

DEFS = """
localparam bit [1:0] CXS_PKT = 2'd0, CXS_BAD = 2'd1, CXS_DEACT = 2'd2,   // driven
                     CXS_EREP = 2'd3;                                     // observed: an err_mask report
localparam bit [1:0] CXS_LINK = 2'd2;                                    // observed: a link cycle down to STOP
localparam int CXS_MAX_CRD = 8, CXS_MAX_WORDS = 16, CXS_HINT_IDLE = 24;
// err_mask bits
localparam int CXS_E_NOCRD = 0, CXS_E_STATE = 1, CXS_E_CNTL = 2, CXS_E_ABORT = 3,
               CXS_E_ORPHAN = 4, CXS_E_LONG = 5, CXS_E_RTN = 6, CXS_E_LAST = 7;
// BAD item variants
localparam bit [1:0] CXS_B_NOCRD = 2'd0, CXS_B_CNTL = 2'd1, CXS_B_STATE = 2'd2, CXS_B_RTN = 2'd3;

function automatic bit cxs_cntl_ok(bit [7:0] c);
  return (!c[1] || (c[0] && !c[2])) && (c[0] || !c[2]) && (!c[4] || (c[3] && !c[5])) && (c[3] || !c[5]) &&
         (c[3] || !c[6]) && (c[4] || !c[7]);
endfunction
function automatic bit cxs_st(bit [7:0] c, int s);
  return (c[0] && c[2] == s[0]) || (c[1] && s == 1);
endfunction
function automatic bit cxs_en(bit [7:0] c, int s);
  return (c[3] && c[5] == s[0]) || (c[4] && s == 1);
endfunction
function automatic bit cxs_ee(bit [7:0] c, int s);
  return (c[3] && c[5] == s[0]) ? c[6] : c[7];
endfunction

// receiver error report for one clock of the bus: credits held, packet state at its start
function automatic bit [7:0] cxs_err_mask(bit valid, bit [7:0] c, bit last, bit rtn, bit ack,
                                          bit [3:0] crd, bit open, bit disc, bit [4:0] plen);
  bit [7:0] m = 0;
  bit cons = valid && crd != 0;
  if ((valid || rtn) && !ack) m[CXS_E_STATE] = 1;
  if (valid && crd == 0) m[CXS_E_NOCRD] = 1;
  if (rtn && crd == 4'(cons)) m[CXS_E_RTN] = 1;
  if (cons && ack) begin
    if (!cxs_cntl_ok(c)) m[CXS_E_CNTL] = 1;
    else begin
      for (int s = 0; s < 2; s++) begin
        if (cxs_st(c, s)) begin
          if (open && !disc) m[CXS_E_ABORT] = 1;
          open = 1; disc = 0; plen = 0;
        end
        if (open) begin
          if (!disc) begin
            if (plen == CXS_MAX_WORDS) begin m[CXS_E_LONG] = 1; disc = 1; end
            else plen++;
          end
          if (cxs_en(c, s)) begin open = 0; disc = 0; end
        end else if (cxs_en(c, s)) m[CXS_E_ORPHAN] = 1;
      end
      if (last && open) m[CXS_E_LAST] = 1;
    end
  end
  return m;
endfunction

function automatic bit [31:0] cxs_xs(bit [31:0] x);
  x ^= x << 13; x ^= x >> 17; x ^= x << 5;
  return x;
endfunction
"""

MODEL = """
module cxs_model (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        cxsvalid,
  input  logic [63:0] cxsdata,
  input  logic [7:0]  cxscntl,
  input  logic        cxslast,
  input  logic        cxscrdrtn,
  input  logic        cxsactivereq,
  output logic        cxscrdgnt,
  output logic        cxsactiveack,
  output logic        cxsdeacthint,
  output logic        pk_valid,
  output logic        pk_sop,
  output logic        pk_eop,
  output logic        pk_err,
  output logic        pk_abort,
  output logic [31:0] pk_data,
  output logic        err_valid,
  output logic [7:0]  err_mask
);
  logic [35:0] fq [0:31];      // {abort, sop, eop, err, data}
  logic [4:0]  wp, rp, p, plen, pl;
  logic [5:0]  cnt, npush;
  logic [3:0]  crd, crd_n;
  logic [7:0]  lfsr, m;
  logic [1:0]  adly;
  logic [4:0]  idle_c;
  logic        open, disc, op, ds, sopn, st, en, ee, cons, pop;
  int          cnt_n;

  function automatic logic cntl_ok(input logic [7:0] c);
    cntl_ok = (!c[1] || (c[0] && !c[2])) && (c[0] || !c[2]) && (!c[4] || (c[3] && !c[5])) && (c[3] || !c[5]) &&
              (c[3] || !c[6]) && (c[4] || !c[7]);
  endfunction

  assign pop = (cnt != 6'd0) && !(lfsr[2] && lfsr[5]);

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < 32; i++) fq[i] <= 36'h0;
      wp <= 5'd0; rp <= 5'd0; cnt <= 6'd0; crd <= 4'd0; lfsr <= 8'hA7; adly <= 2'd0; idle_c <= 5'd0;
      open <= 1'b0; disc <= 1'b0; plen <= 5'd0;
      cxscrdgnt <= 1'b0; cxsactiveack <= 1'b0; cxsdeacthint <= 1'b0;
      pk_valid <= 1'b0; pk_sop <= 1'b0; pk_eop <= 1'b0; pk_err <= 1'b0; pk_abort <= 1'b0; pk_data <= 32'h0;
      err_valid <= 1'b0; err_mask <= 8'h0;
    end else begin
      lfsr <= {lfsr[6:0], lfsr[7] ^ lfsr[5] ^ lfsr[4] ^ lfsr[3]};
      m = 8'h0; npush = 6'd0; sopn = 1'b0;
      op = open; ds = disc; pl = plen;
      // ---- credits and link state of the flit / return
      if ((cxsvalid || cxscrdrtn) && !cxsactiveack) m[1] = 1'b1;
      if (cxsvalid && crd == 4'd0) m[0] = 1'b1;
      cons = cxsvalid && crd != 4'd0;
      if (cxscrdrtn && crd == {3'b0, cons}) m[6] = 1'b1;
      // ---- two slots, START before END within a slot
      if (cons && cxsactiveack) begin
        if (!cntl_ok(cxscntl)) m[2] = 1'b1;
        else begin
          for (int s = 0; s < 2; s++) begin
            st = (cxscntl[0] && cxscntl[2] == s[0]) || (cxscntl[1] && s == 1);
            en = (cxscntl[3] && cxscntl[5] == s[0]) || (cxscntl[4] && s == 1);
            ee = (cxscntl[3] && cxscntl[5] == s[0]) ? cxscntl[6] : cxscntl[7];
            if (st) begin
              if (op && !ds) begin
                p = wp + npush[4:0]; fq[p] <= {4'b1011, 32'h0}; npush = npush + 6'd1; m[3] = 1'b1;
              end
              op = 1'b1; ds = 1'b0; pl = 5'd0; sopn = 1'b1;
            end
            if (op) begin
              if (!ds) begin
                p = wp + npush[4:0];
                if (pl == 5'd16) begin fq[p] <= {4'b1011, 32'h0}; m[5] = 1'b1; ds = 1'b1; end
                else begin fq[p] <= {1'b0, sopn, en, en & ee, cxsdata[32 * s +: 32]}; pl = pl + 5'd1; end
                npush = npush + 6'd1; sopn = 1'b0;
              end
              if (en) begin op = 1'b0; ds = 1'b0; end
            end else if (en) m[4] = 1'b1;
          end
          if (cxslast && op) m[7] = 1'b1;
        end
      end
      open <= op; disc <= ds; plen <= pl;
      wp   <= wp + npush[4:0];
      cnt  <= cnt + npush - {5'b0, pop};
      // ---- word port
      pk_valid <= pop;
      if (pop) begin
        {pk_abort, pk_sop, pk_eop, pk_err, pk_data} <= fq[rp];
        rp <= rp + 5'd1;
      end
      // ---- credit grant: room for three FIFO entries per credit out
      crd_n = crd + {3'b0, cxscrdgnt} - {3'b0, cons} - {3'b0, cxscrdrtn && !m[6]};
      crd   <= crd_n;
      cnt_n = int'(cnt) + int'(npush) - int'(pop);
      cxscrdgnt <= cxsactivereq && cxsactiveack && crd_n < 4'd8 && (cnt_n + 3 * (int'(crd_n) + 1) <= 32) &&
                   lfsr[1:0] != 2'b00;
      // ---- link activation
      if (!cxsactivereq && !cxsactiveack) adly <= lfsr[3:2];
      else if (cxsactivereq && !cxsactiveack) begin
        if (adly == 2'd0) cxsactiveack <= 1'b1;
        else adly <= adly - 2'd1;
      end else if (!cxsactivereq && cxsactiveack && crd_n == 4'd0) cxsactiveack <= 1'b0;
      // ---- deactivation hint after 24 idle clocks in RUN
      if (cxsactivereq && cxsactiveack && !cxsvalid) begin
        if (idle_c == 5'd23) cxsdeacthint <= 1'b1;
        else idle_c <= idle_c + 5'd1;
      end else begin
        idle_c <= 5'd0; cxsdeacthint <= 1'b0;
      end
      err_valid <= m != 8'h0;
      err_mask  <= m;
    end
  end
endmodule
"""

SVA = """
// no X on the receiver's outputs out of reset
assert property (@(posedge clk) disable iff (!rst_n) !$isunknown({cxscrdgnt, cxsactiveack, cxsdeacthint, pk_valid, err_valid}))
  else $error("CXS: X on CXSCRDGNT / CXSACTIVEACK / CXSDEACTHINT / pk_valid / err_valid");
assert property (@(posedge clk) disable iff (!rst_n) cxsvalid |-> !$isunknown({cxsdata, cxscntl, cxslast}))
  else $error("CXS: X on CXSDATA / CXSCNTL / CXSLAST with CXSVALID");
assert property (@(posedge clk) disable iff (!rst_n) !$isunknown({cxsvalid, cxscrdrtn, cxsactivereq}))
  else $error("CXS: X on CXSVALID / CXSCRDRTN / CXSACTIVEREQ");
// transmitter: activation handshake
assert property (@(posedge clk) disable iff (!rst_n) cxsactivereq && !cxsactiveack |=> cxsactivereq)
  else $error("CXS: CXSACTIVEREQ dropped in ACTIVATE");
assert property (@(posedge clk) disable iff (!rst_n) !cxsactivereq && cxsactiveack |=> !cxsactivereq)
  else $error("CXS: CXSACTIVEREQ raised in DEACTIVATE");
// receiver
assert property (@(posedge clk) disable iff (!rst_n) $rose(cxsactiveack) |-> $past(cxsactivereq))
  else $error("CXS: CXSACTIVEACK raised without CXSACTIVEREQ");
assert property (@(posedge clk) disable iff (!rst_n) $fell(cxsactiveack) |-> !$past(cxsactivereq))
  else $error("CXS: CXSACTIVEACK dropped while CXSACTIVEREQ is high");
assert property (@(posedge clk) disable iff (!rst_n) cxscrdgnt |-> cxsactiveack)
  else $error("CXS: credit granted outside RUN / DEACTIVATE");
assert property (@(posedge clk) disable iff (!rst_n) cxsdeacthint |-> cxsactiveack)
  else $error("CXS: CXSDEACTHINT with the link down");
assert property (@(posedge clk) disable iff (!rst_n) pk_valid && pk_abort |-> pk_eop && pk_err && !pk_sop)
  else $error("CXS: abort marker without pk_eop / pk_err");
assert property (@(posedge clk) disable iff (!rst_n) err_valid |-> err_mask != 8'h0)
  else $error("CXS: err_valid with an empty mask");
cover property (@(posedge clk) disable iff (!rst_n) cxsvalid && cxscntl[1] && cxscntl[4]);
cover property (@(posedge clk) disable iff (!rst_n) cxsvalid && cxscntl[3] && !cxscntl[5] && cxscntl[0] && cxscntl[2]);
cover property (@(posedge clk) disable iff (!rst_n) !cxsactivereq && cxsactiveack && cxscrdrtn);
cover property (@(posedge clk) disable iff (!rst_n) cxsdeacthint ##[1:8] !cxsactivereq);
cover property (@(posedge clk) disable iff (!rst_n) pk_valid && pk_abort);
"""

SMOKE = """
int checks = 0;
int fails  = 0;

logic clk = 1'b0;
logic rst_n = 1'b0;
logic        cxsvalid = 0, cxslast = 0, cxscrdrtn = 0, cxsactivereq = 0;
logic [63:0] cxsdata = 0;
logic [7:0]  cxscntl = 0;
wire         cxscrdgnt, cxsactiveack, cxsdeacthint, pk_valid, pk_sop, pk_eop, pk_err, pk_abort, err_valid;
wire  [31:0] pk_data;
wire  [7:0]  err_mask;

always #5 clk = ~clk;

cxs_model u_dut (.clk(clk), .rst_n(rst_n), .cxsvalid(cxsvalid), .cxsdata(cxsdata), .cxscntl(cxscntl),
                 .cxslast(cxslast), .cxscrdrtn(cxscrdrtn), .cxsactivereq(cxsactivereq), .cxscrdgnt(cxscrdgnt),
                 .cxsactiveack(cxsactiveack), .cxsdeacthint(cxsdeacthint), .pk_valid(pk_valid), .pk_sop(pk_sop),
                 .pk_eop(pk_eop), .pk_err(pk_err), .pk_abort(pk_abort), .pk_data(pk_data),
                 .err_valid(err_valid), .err_mask(err_mask));

task automatic chk(input bit ok, input string msg);
  checks++;
  if (!ok) begin fails++; $display("  [FAIL] %s", msg); end
endtask

// receiver-side log, filled at every posedge
logic [35:0] o_e [0:1023];
logic [7:0]  emask = 0;
int no = 0, ne = 0, ngnt = 0, nused = 0, nret = 0, gnt_bad = 0, max_held = 0, nact = 0, nwait = 0;
int qc = 0, hint_q = -1;
logic hint_p = 0;
function automatic int held(); held = ngnt - nused - nret; endfunction
always @(posedge clk) begin
  if (pk_valid) begin o_e[no % 1024] = {pk_abort, pk_sop, pk_eop, pk_err, pk_data}; no++; end
  if (err_valid) begin emask = emask | err_mask; ne++; end
  if (cxscrdgnt) ngnt++;
  if (cxscrdgnt && !(cxsactivereq && cxsactiveack)) gnt_bad++;
  if (held() > max_held) max_held = held();
  if (cxsactivereq && !cxsactiveack) nact++;
  if (cxsvalid) qc = 0; else qc++;
  if (cxsdeacthint && !hint_p) hint_q = qc;
  hint_p = cxsdeacthint;
end

task automatic idle(input int n); repeat (n) @(negedge clk); endtask
// one flit with a credit (waits for one)
task automatic fl(input logic [7:0] c, input logic [31:0] d0, input logic [31:0] d1, input bit lst = 0);
  int to = 0;
  while (held() == 0 && to < 300) begin cxsvalid = 0; @(negedge clk); to++; nwait++; end
  cxsvalid = 1; cxscntl = c; cxsdata = {d1, d0}; cxslast = lst; nused++;
  @(negedge clk);
  cxsvalid = 0; cxscntl = 0; cxslast = 0;
endtask
// one clock of CXSVALID / CXSCRDRTN with no credit check
task automatic raw(input logic [7:0] c, input bit v, input bit r);
  cxsvalid = v; cxscntl = c; cxscrdrtn = r; cxsdata = 64'h0;
  @(negedge clk);
  cxsvalid = 0; cxscntl = 0; cxscrdrtn = 0;
endtask
task automatic up(output int d);
  cxsactivereq = 1; d = 0;
  while (!cxsactiveack && d < 50) begin @(negedge clk); d++; end
endtask
// drop CXSACTIVEREQ, return every credit until CXSACTIVEACK falls
task automatic down(output int r);
  int to = 0;
  cxsactivereq = 0; r = 0;
  while (cxsactiveack && to < 100) begin
    if (held() > 0) begin cxscrdrtn = 1; nret++; r++; end else cxscrdrtn = 0;
    @(negedge clk); to++;
  end
  cxscrdrtn = 0;
endtask
task automatic drain();
  int q = 0;
  while (q < 12) begin @(negedge clk); if (pk_valid) q = 0; else q++; end
endtask
int o0, ne0, d, r;
function automatic bit oe(input int k, input bit ab, input bit sop, input bit eop, input bit err, input logic [31:0] dat);
  oe = o_e[(o0 + k) % 1024] === {ab, sop, eop, err, dat};
endfunction
function automatic bit mk(input int k);   // abort marker
  mk = o_e[(o0 + k) % 1024] === {4'b1011, 32'h0};
endfunction

initial begin
  idle(3);
  chk(!cxscrdgnt && !cxsactiveack && !cxsdeacthint && !pk_valid && !err_valid, "idle in reset");
  @(negedge clk); rst_n = 1; idle(3);
  chk(!cxsactiveack && !cxscrdgnt, "STOP: no CXSACTIVEACK, no credits");
  // ---- activation, then the credit limit
  up(d);
  chk(d >= 1 && d <= 4, $sformatf("CXSACTIVEACK %0d clocks after CXSACTIVEREQ", d));
  chk(ngnt == 0, "no credit before RUN");
  idle(24);
  chk(held() == 8 && max_held == 8, $sformatf("8 credits granted, no more (%0d)", held()));

  // ---- one-slot packet, two-slot packet, two packets in one flit
  o0 = no;
  fl(8'h09, 32'h1111_0001, 32'hDEAD_BEEF);
  fl(8'h29, 32'h2222_0001, 32'h2222_0002);
  fl(8'h1B, 32'h3333_0001, 32'h4444_0001);
  drain();
  chk(no == o0 + 5, $sformatf("five words out (%0d)", no - o0));
  chk(oe(0, 0, 1, 1, 0, 32'h1111_0001), "START0 + END0 in slot 0: one word, slot 1 ignored");
  chk(oe(1, 0, 1, 0, 0, 32'h2222_0001) && oe(2, 0, 0, 1, 0, 32'h2222_0002), "END0PTR = 1: two-word packet");
  chk(oe(3, 0, 1, 1, 0, 32'h3333_0001) && oe(4, 0, 1, 1, 0, 32'h4444_0001), "START1 / END1: two packets in a flit");
  // ---- packets across flits, the next one starting in the slot after an END
  o0 = no;
  fl(8'h05, 32'hBAD0_0000, 32'h5000_0000);    // START0 in slot 1, slot 0 idle
  fl(8'h00, 32'h5000_0001, 32'h5000_0002);
  fl(8'h0D, 32'h5000_0003, 32'h6000_0000);    // END0 slot 0, START0 slot 1
  fl(8'h28, 32'h6000_0001, 32'h6000_0002);    // END0 slot 1
  drain();
  chk(no == o0 + 7 && oe(0, 0, 1, 0, 0, 32'h5000_0000) && oe(1, 0, 0, 0, 0, 32'h5000_0001) &&
      oe(2, 0, 0, 0, 0, 32'h5000_0002) && oe(3, 0, 0, 1, 0, 32'h5000_0003), "four-word packet over three flits");
  chk(oe(4, 0, 1, 0, 0, 32'h6000_0000) && oe(5, 0, 0, 0, 0, 32'h6000_0001) && oe(6, 0, 0, 1, 0, 32'h6000_0002),
      "packet starting in the slot after an END");
  chk(ne == 0 && emask == 0, "no error so far");
  // ---- END0ERR / END1ERR
  o0 = no;
  fl(8'h49, 32'h7000_0000, 32'h0);
  fl(8'h9B, 32'h7000_0001, 32'h7000_0002);
  fl(8'h5B, 32'h7000_0003, 32'h7000_0004);
  fl(8'h69, 32'h7000_0005, 32'h7000_0006);
  drain();
  chk(oe(0, 0, 1, 1, 1, 32'h7000_0000), "END0ERR on a one-slot packet");
  chk(oe(1, 0, 1, 1, 0, 32'h7000_0001) && oe(2, 0, 1, 1, 1, 32'h7000_0002), "END1ERR: only the second packet");
  chk(oe(3, 0, 1, 1, 1, 32'h7000_0003) && oe(4, 0, 1, 1, 0, 32'h7000_0004), "END0ERR: only the first packet");
  chk(oe(5, 0, 1, 0, 0, 32'h7000_0005) && oe(6, 0, 0, 1, 1, 32'h7000_0006), "END0ERR with END0PTR = 1");
  chk(ne == 0, "END errors are not receiver errors");

  // ---- START while a packet is open: abort marker, then the new packet
  o0 = no; emask = 0; ne0 = ne;
  fl(8'h01, 32'h8000_0000, 32'h8000_0001);
  fl(8'h09, 32'h8100_0000, 32'h0);
  fl(8'h01, 32'h8200_0000, 32'h8200_0001);
  fl(8'h2D, 32'h8200_0002, 32'h8300_0000);    // data in slot 0, START0 + END0 in slot 1
  drain();
  chk(no == o0 + 9, $sformatf("aborts: nine entries (%0d)", no - o0));
  chk(oe(0, 0, 1, 0, 0, 32'h8000_0000) && oe(1, 0, 0, 0, 0, 32'h8000_0001) && mk(2) && oe(3, 0, 1, 1, 0, 32'h8100_0000),
      "START in slot 0 of an open packet: marker before the new packet");
  chk(oe(4, 0, 1, 0, 0, 32'h8200_0000) && oe(5, 0, 0, 0, 0, 32'h8200_0001) && oe(6, 0, 0, 0, 0, 32'h8200_0002) &&
      mk(7) && oe(8, 0, 1, 1, 0, 32'h8300_0000), "START in slot 1: slot 0 still belongs to the open packet");
  chk(emask == 8'h08 && ne == ne0 + 2, "ABORT reported for each");
  // ---- END with no packet open; data with no START is ignored
  o0 = no; emask = 0; ne0 = ne;
  fl(8'h00, 32'h9000_0000, 32'h9000_0001);
  fl(8'h08, 32'h9000_0002, 32'h9000_0003);
  fl(8'h18, 32'h9000_0004, 32'h9000_0005);
  fl(8'h00, 32'h9000_0006, 32'h9000_0007, 1);
  drain();
  chk(no == o0 && emask == 8'h10 && ne == ne0 + 2, "orphan ENDs reported, nothing output");

  // ---- 16 words: the maximum
  o0 = no; emask = 0; ne0 = ne;
  fl(8'h01, 32'hA000_0000, 32'hA000_0001);
  for (int i = 1; i < 7; i++) fl(8'h00, 32'hA000_0000 + 2 * i, 32'hA000_0001 + 2 * i);
  fl(8'h28, 32'hA000_000E, 32'hA000_000F);
  drain();
  begin
    bit ok;
    ok = (no == o0 + 16) && oe(0, 0, 1, 0, 0, 32'hA000_0000) && oe(15, 0, 0, 1, 0, 32'hA000_000F);
    for (int i = 1; i < 15; i++) if (!oe(i, 0, 0, 0, 0, 32'hA000_0000 + i)) ok = 0;
    chk(ok && ne == ne0, "16-word packet passes whole");
  end
  // ---- 17 words: cut after 16 with a marker; its END is not an orphan
  o0 = no; emask = 0; ne0 = ne;
  fl(8'h01, 32'hB000_0000, 32'hB000_0001);
  for (int i = 1; i < 8; i++) fl(8'h00, 32'hB000_0000 + 2 * i, 32'hB000_0001 + 2 * i);
  fl(8'h08, 32'hB000_0010, 32'h0);
  drain();
  begin
    bit ok;
    ok = (no == o0 + 17) && mk(16);
    for (int i = 0; i < 16; i++) if (!oe(i, 0, i == 0, 0, 0, 32'hB000_0000 + i)) ok = 0;
    chk(ok, $sformatf("17-word packet: 16 words and a marker (%0d)", no - o0));
    chk(emask == 8'h20 && ne == ne0 + 1, "LONG reported once");
  end
  // ---- 20 words and no END, then a START: no abort (already cut)
  o0 = no; emask = 0; ne0 = ne;
  fl(8'h01, 32'hC000_0000, 32'hC000_0001);
  for (int i = 1; i < 10; i++) fl(8'h00, 32'hC000_0000 + 2 * i, 32'hC000_0001 + 2 * i);
  fl(8'h09, 32'hC100_0000, 32'h0);
  drain();
  chk(no == o0 + 18 && mk(16) && oe(17, 0, 1, 1, 0, 32'hC100_0000) && emask == 8'h20 && ne == ne0 + 1,
      "words after the cut dropped, START after the cut is not an abort");

  // ---- malformed CXSCNTL: dropped, the open packet carries on
  o0 = no; emask = 0; ne0 = ne;
  fl(8'h01, 32'hD000_0000, 32'hD000_0001);
  fl(8'h02, 32'hEEEE_0000, 32'hEEEE_0001);    // START1 alone
  fl(8'h07, 32'hEEEE_0002, 32'hEEEE_0003);    // START1 with START0 in slot 1
  fl(8'h04, 32'hEEEE_0004, 32'hEEEE_0005);    // START0PTR without START0
  fl(8'h10, 32'hEEEE_0006, 32'hEEEE_0007);    // END1 alone
  fl(8'h38, 32'hEEEE_0008, 32'hEEEE_0009);    // END1 with END0 in slot 1
  fl(8'h20, 32'hEEEE_000A, 32'hEEEE_000B);    // END0PTR without END0
  fl(8'h40, 32'hEEEE_000C, 32'hEEEE_000D);    // END0ERR without END0
  fl(8'h89, 32'hEEEE_000E, 32'hEEEE_000F);    // END1ERR without END1
  fl(8'h28, 32'hD000_0002, 32'hD000_0003);
  drain();
  chk(no == o0 + 4 && oe(0, 0, 1, 0, 0, 32'hD000_0000) && oe(1, 0, 0, 0, 0, 32'hD000_0001) &&
      oe(2, 0, 0, 0, 0, 32'hD000_0002) && oe(3, 0, 0, 1, 0, 32'hD000_0003), "malformed flits dropped");
  chk(emask == 8'h04 && ne == ne0 + 8, $sformatf("CNTL reported for each (%0d)", ne - ne0));
  // ---- CXSLAST with a packet still open
  o0 = no; emask = 0; ne0 = ne;
  fl(8'h09, 32'hE000_0000, 32'h0, 1);
  fl(8'h01, 32'hE100_0000, 32'hE100_0001, 1);
  fl(8'h08, 32'hE100_0002, 32'h0, 1);
  drain();
  chk(no == o0 + 4 && emask == 8'h80 && ne == ne0 + 1, "CXSLAST: only the flit that leaves a packet open");

  // ---- a flit without a credit
  emask = 0; ne0 = ne;
  while (held() > 0) fl(8'h00, 32'h0, 32'h0);
  o0 = no;
  raw(8'h09, 1, 0);
  drain();
  chk(no == o0 && emask == 8'h01 && ne == ne0 + 1, "flit without a credit: NOCRD, dropped");
  // ---- a credit return with no credit held
  idle(12);
  emask = 0; ne0 = ne;
  while (held() > 0) begin cxscrdrtn = 1; nret++; @(negedge clk); end
  raw(8'h00, 0, 1);
  idle(2);
  chk(emask == 8'h40 && ne == ne0 + 1, "credit return underflow: RTN");
  // ---- deactivation hint
  idle(30);
  chk(cxsdeacthint && hint_q == 25, $sformatf("CXSDEACTHINT after 24 idle clocks (%0d)", hint_q));
  fl(8'h00, 32'h0, 32'h0);
  #1; chk(!cxsdeacthint, "a flit clears CXSDEACTHINT");
  // ---- deactivate with credits out; a flit in DEACTIVATE is taken
  idle(14);
  chk(held() == 8, "credits back to 8");
  o0 = no;
  cxsactivereq = 0; @(negedge clk);
  chk(cxsactiveack, "CXSACTIVEACK held while credits are out");
  fl(8'h09, 32'hF000_0000, 32'h0);
  down(r);
  chk(r == 7 && held() == 0, $sformatf("seven credits returned (%0d)", r));
  chk(!cxsactiveack && !cxscrdgnt && gnt_bad == 0, "STOP after the last return");
  drain();
  chk(no == o0 + 1 && oe(0, 0, 1, 1, 0, 32'hF000_0000), "flit in DEACTIVATE accepted");
  idle(4);
  chk(!cxsactiveack && ngnt - nused - nret == 0, "no credit in STOP");
  // ---- flit and credit return outside the link
  emask = 0; ne0 = ne;
  raw(8'h09, 1, 0);
  idle(1);
  chk(emask == 8'h03, "flit in STOP: STATE + NOCRD");
  emask = 0;
  raw(8'h00, 0, 1);
  idle(1);
  chk(emask == 8'h42, "credit return in STOP: STATE + RTN");
  emask = 0;
  cxsactivereq = 1;
  raw(8'h09, 1, 0);
  idle(1);
  chk(emask == 8'h03 && ne == ne0 + 3, "flit in ACTIVATE: STATE + NOCRD");
  up(d);
  chk(cxsactiveack, "RUN again");
  // ---- flood: two-word packets back to back, credits throttle the FIFO
  o0 = no; emask = 0; ne0 = ne;
  begin
    int w0;
    bit ok;
    w0 = nwait; ok = 1;
    for (int i = 0; i < 40; i++) fl(8'h29, 32'h0100_0000 * i + 1, 32'h0100_0000 * i + 2);
    drain();
    for (int i = 0; i < 40; i++)
      if (!oe(2 * i, 0, 1, 0, 0, 32'h0100_0000 * i + 1) || !oe(2 * i + 1, 0, 0, 1, 0, 32'h0100_0000 * i + 2)) ok = 0;
    chk(ok && no == o0 + 80 && ne == ne0, "80 words in order, none lost");
    chk(nwait - w0 >= 20 && max_held == 8, $sformatf("credit wait states %0d, max held %0d", nwait - w0, max_held));
  end
  chk(nact == 6 && nwait == 27 && ngnt == 162, $sformatf("golden: ACTIVATE clocks %0d, waits %0d, grants %0d", nact, nwait, ngnt));

  // ---- reset with a packet open
  fl(8'h01, 32'h1200_0000, 32'h1200_0001);
  @(negedge clk); rst_n = 0; idle(2);
  chk(!cxsactiveack && !cxscrdgnt && !pk_valid && !err_valid && !cxsdeacthint, "reset clears the receiver");
  ngnt = 0; nused = 0; nret = 0;
  rst_n = 1; drain();
  up(d); idle(12);
  chk(held() == 8, "credits again after reset");
  o0 = no; emask = 0; ne0 = ne;
  fl(8'h08, 32'h1200_0002, 32'h0);
  fl(8'h09, 32'h1300_0000, 32'h0);
  drain();
  chk(no == o0 + 1 && oe(0, 0, 1, 1, 0, 32'h1300_0000) && emask == 8'h10, "reset closed the open packet");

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
    vip="CXS-VIP", p="cxs", P="CXS", dir="cxs", family="Interconnect",
    desc="CXS stream interface transmitter VIP: credits (CXSCRDGNT / CXSCRDRTN), the CXSACTIVEREQ / ACK link "
         "activation states and CXSDEACTHINT, two packets per flit with START / END pointers and END errors, "
         "against a credit-based receiver with a packet word port and an error report.",
    about="""
The DUT model is a CXS receiver. It runs the link activation states (STOP,
ACTIVATE, RUN, DEACTIVATE), grants up to 8 credits while its 32-entry FIFO has
room, keeps CXSACTIVEACK up after CXSACTIVEREQ falls until every credit is
back, and hints a deactivation after 24 idle clocks. Each 64-bit flit has two
32-bit slots; CXSCNTL carries two START and two END flags with pointers and an
error bit per END (the bit positions are this VIP's own layout). Packets go out
word by word with SOP / EOP / error; an open packet hit by a new START, or a
packet longer than 16 words, ends with an abort marker. Off-spec traffic (no
credit, outside the link, malformed CXSCNTL, orphan END, credit return with no
credit, CXSLAST inside a packet) is reported on err_mask.

The driver is a transmitter: it counts credits, activates the link before a
packet, deactivates on request or on CXSDEACTHINT (returning every unused
credit), packs the next packet into slot 1 after an END in slot 0, and can
inject each error on purpose. The monitor rebuilds the packets from the flits
and pairs them with the word port, follows the credits and link cycles, and
reports every clock with an error; the scoreboard predicts the output of each
packet, the error mask of each clock and the credits left at STOP.""",
    timeout=400,
    ports=[
        ("in", "logic", "cxsvalid"), ("in", "logic [63:0]", "cxsdata"), ("in", "logic [7:0]", "cxscntl"),
        ("in", "logic", "cxslast"), ("in", "logic", "cxscrdrtn"), ("in", "logic", "cxsactivereq"),
        ("out", "logic", "cxscrdgnt"), ("out", "logic", "cxsactiveack"), ("out", "logic", "cxsdeacthint"),
        ("out", "logic", "pk_valid"), ("out", "logic", "pk_sop"), ("out", "logic", "pk_eop"),
        ("out", "logic", "pk_err"), ("out", "logic", "pk_abort"), ("out", "logic [31:0]", "pk_data"),
        ("out", "logic", "err_valid"), ("out", "logic [7:0]", "err_mask"),
    ],
    defs=DEFS,
    cfg="""int unsigned honor_hint = 1;   // deactivate on CXSDEACTHINT before the next packet""",
    fields=[
        ("bit [1:0]", "kind", "req", "norand"),
        ("bit [31:0]", "data", "req", "q"),        # packet words
        ("bit", "eerr", "req", "norand"),          # END error flag on its END
        ("bit [1:0]", "mal", "req", "norand"),     # 0 ends with END, 1 ended by the next START, 2 no START (driver only)
        ("bit", "e_valid", "req", "norand"),       # ERR: the bus in the clock reported
        ("bit [7:0]", "e_cntl", "req", "norand"),
        ("bit", "e_last", "req", "norand"),
        ("bit", "e_rtn", "req", "norand"),
        ("bit", "e_ack", "req", "norand"),
        ("bit [3:0]", "e_crd", "req", "norand"),   # credits held at the start of the clock
        ("bit", "e_open", "req", "norand"),        # packet state at the start of the clock
        ("bit", "e_disc", "req", "norand"),
        ("bit [4:0]", "e_plen", "req", "norand"),
        ("bit [31:0]", "out_data", "rsp", "q"),    # PKT: words on the word port
        ("bit", "out_err", "rsp"),
        ("bit", "out_abort", "rsp"),
        ("bit", "out_ok", "rsp"),                  # PKT: SOP on the first word only, error on the last only
        ("bit [7:0]", "mask", "rsp"),              # ERR: err_mask
        ("bit [3:0]", "crd_end", "rsp"),           # LINK: credits held when CXSACTIVEACK fell
        ("bit [31:0]", "seed", "info", "rand"),
        ("bit [1:0]", "sub", "info"),              # BAD: variant
        ("bit [4:0]", "gap", "info"),
        ("bit", "pack", "info"),                   # may share a flit with the packet before
        ("bit", "lasterr", "info"),                # CXSLAST on a flit inside the packet
        ("bit [31:0]", "tail", "info"),            # mal 1: the one-word packet whose START ends this one
        ("bit", "merged", "info"),                 # monitor: started in slot 1 after an END in slot 0
        ("bit", "in_done", "info"),
        ("bit", "out_done", "info"),
        ("int unsigned", "dly", "info"),           # LINK: ACTIVATE clocks
        ("int unsigned", "nrtn", "info"),          # LINK: credits returned in DEACTIVATE
        ("int unsigned", "nflit", "info"),         # LINK: flits in DEACTIVATE
        ("bit", "hint", "info"),                   # LINK: CXSDEACTHINT seen
    ],
    constraints="""
constraint c_seed { seed != 0; }
""",
    tr_functions="""
function int unsigned nw(); return data.size(); endfunction

// n words from s
function void fill(int unsigned n, bit [31:0] s);
  bit [31:0] x = s | 32'h1;
  data.delete();
  for (int unsigned i = 0; i < n; i++) begin x = cxs_xs(x); data.push_back(x); end
  tail = cxs_xs(x ^ 32'h5A5A_5A5A);
endfunction

// the item is built from seed (Verilator can return solutions that break constraints)
function void post_randomize();
  bit [31:0] x = cxs_xs(seed | 32'h1);
  int unsigned r = x % 100, n;
  kind = CXS_PKT; mal = 0; eerr = 0; sub = 0; gap = 0; pack = 0; lasterr = 0;
  x = cxs_xs(x);
  if (r < 6) begin kind = CXS_BAD; sub = x[1:0]; data.delete(); return; end
  if (r < 11) begin kind = CXS_DEACT; gap = 5'(2 + x % 6); data.delete(); return; end
  r = x % 100; x = cxs_xs(x);
  n = (r < 15) ? 1 : (r < 75) ? 2 + x % 7 : (r < 90) ? 9 + x % 8 : 17 + x % 4;
  x = cxs_xs(x);
  mal  = (x % 20 == 0) ? 2'd1 : (x % 20 == 1) ? 2'd2 : 2'd0;
  eerr = (x[7:5] == 3'd0) && mal == 0;
  pack = (x[11:8] % 3) != 0;
  gap  = (x[13:12] == 2'd0) ? 5'(x[16:14] % 6) : 5'd0;
  lasterr = (x[22:18] == 5'd0) && n > 2;
  fill(n, x);
endfunction
""",
    drv_rsp=False,
    drv_ap_manual=True,
    drv_desc="transmitter: credit counting, link activation / deactivation (also on CXSDEACTHINT), two packets "
             "per flit, error injection; publishes the packets it sends",
    drv_members="""bit busy = 0, req_d = 0, ack_s = 0, hint_s = 0;
int crd = 0;                 // credits held
time t_s = '1;               // time of the last sample()
bit pend = 0, p_last = 0;    // last flit of a packet ending in slot 0, kept for the next packet
bit [7:0] p_cntl;
bit [31:0] p_d0;
int unsigned p_age = 0;""",
    drv_tasks="""
// once per clock: credits granted, link state, hint
function void sample();
  if (t_s != $time) begin
    t_s = $time;
    if (vif.drv_cb.cxscrdgnt === 1'b1) crd++;
    ack_s  = (vif.drv_cb.cxsactiveack === 1'b1);
    hint_s = (vif.drv_cb.cxsdeacthint === 1'b1);
  end
endfunction

task tick();
  @(vif.drv_cb);
  sample();
endtask

// one flit, once a credit is held; returns at the clock that samples it
task flit(bit [7:0] c, bit [31:0] d0, bit [31:0] d1, bit last);
  int unsigned to = 0;
  while (crd == 0 && to < cfg.timeout_cycles) begin vif.drv_cb.cxsvalid <= 1'b0; tick(); to++; end
  if (crd == 0) `uvm_error("TIMEOUT", "CXS: no credit granted")
  else crd--;
  vif.drv_cb.cxsvalid <= 1'b1; vif.drv_cb.cxscntl <= c; vif.drv_cb.cxsdata <= {d1, d0}; vif.drv_cb.cxslast <= last;
  tick();
endtask

// one clock of CXSVALID / CXSCRDRTN with no credit check (error injection)
task raw(bit v, bit r, bit [7:0] c);
  if (v && crd > 0) crd--;
  if (r && crd > 0) crd--;
  vif.drv_cb.cxsvalid <= v; vif.drv_cb.cxscntl <= c; vif.drv_cb.cxsdata <= '0; vif.drv_cb.cxslast <= 1'b0;
  vif.drv_cb.cxscrdrtn <= r;
  tick();
  vif.drv_cb.cxscrdrtn <= 1'b0;
endtask

task bus_idle();
  vif.drv_cb.cxsvalid <= 1'b0; vif.drv_cb.cxscntl <= '0; vif.drv_cb.cxslast <= 1'b0;
  tick();
endtask

task flush_pend();
  if (pend) begin pend = 0; flit(p_cntl, p_d0, 32'h0, p_last); bus_idle(); end
endtask

task link_up();
  int unsigned to = 0;
  while (ack_s && !req_d) tick();          // DEACTIVATE: wait for STOP
  if (!req_d) begin vif.drv_cb.cxsactivereq <= 1'b1; req_d = 1; end
  while (!ack_s && to < cfg.timeout_cycles) begin tick(); to++; end
  if (!ack_s) `uvm_error("TIMEOUT", "CXS: CXSACTIVEACK not raised")
endtask

// drop CXSACTIVEREQ and return every credit until CXSACTIVEACK falls
task link_down();
  int unsigned to = 0;
  flush_pend();
  if (!req_d) return;
  if (!ack_s) link_up();
  vif.drv_cb.cxsactivereq <= 1'b0; req_d = 0;
  tick();
  while (ack_s && to < cfg.timeout_cycles) begin
    if (crd > 0) begin vif.drv_cb.cxscrdrtn <= 1'b1; crd--; end
    else vif.drv_cb.cxscrdrtn <= 1'b0;
    tick(); to++;
  end
  vif.drv_cb.cxscrdrtn <= 1'b0;
  if (ack_s) `uvm_error("TIMEOUT", "CXS: CXSACTIVEACK not dropped")
endtask

task send_pkt(cxs_transaction t);
  bit [31:0] w[$];
  bit st[$], en[$], ee[$];
  int unsigned n, k = 0, nf = 0;
  if (pend && (t.gap != 0 || t.mal == 2 || !t.pack)) flush_pend();
  if (t.gap != 0) repeat (t.gap) tick();
  if (hint_s && cfg.honor_hint) link_down();
  link_up();
  foreach (t.data[i]) begin
    w.push_back(t.data[i]); st.push_back(i == 0 && t.mal != 2);
    en.push_back(i == t.data.size() - 1 && t.mal != 1); ee.push_back(t.eerr);
  end
  if (t.mal == 1) begin w.push_back(t.tail); st.push_back(1); en.push_back(1); ee.push_back(0); end
  n = w.size();
  while (k < n) begin
    bit [7:0] c = 0;
    bit [31:0] d[2];
    int unsigned ns = 0, ne = 0;
    bit used1 = 0, lst;
    d[0] = 0; d[1] = 0;
    for (int s = 0; s < 2; s++) begin
      if (s == 0 && pend) begin
        d[0] = p_d0; c = p_cntl; ns = p_cntl[0]; ne = 1; pend = 0;
        continue;
      end
      if (k < n) begin
        d[s] = w[k];
        if (s == 1) used1 = 1;
        if (st[k]) begin
          if (ns == 0) begin c[0] = 1; c[2] = s[0]; end else c[1] = 1;
          ns++;
        end
        if (en[k]) begin
          if (ne == 0) begin c[3] = 1; c[5] = s[0]; c[6] = ee[k]; end else begin c[4] = 1; c[7] = ee[k]; end
          ne++;
        end
        k++;
      end
    end
    // CXSLAST: on the last flit (no packet open after it), or on the first one on purpose
    lst = (k == n) ? t.seed[3] : (t.lasterr && nf == 0);
    if (k == n && !used1 && en[n - 1] && t.mal != 2 && !lst) begin
      pend = 1; p_cntl = c; p_d0 = d[0]; p_last = 0; p_age = 0;
    end else begin
      flit(c, d[0], d[1], lst);
      nf++;
    end
  end
  if (nf != 0) bus_idle();
  if (t.mal != 2) begin
    cxs_transaction c;
    $cast(c, t.clone());
    if (t.mal == 1) c.eerr = 0;
    ap.write(c);
    if (t.mal == 1) begin
      c = cxs_transaction::type_id::create("t");
      c.kind = CXS_PKT; c.data.push_back(t.tail); c.tag = t.tag;
      ap.write(c);
    end
  end
endtask

task bad(cxs_transaction t);
  int unsigned to = 0;
  bit [7:0] bc[8] = '{8'h02, 8'h07, 8'h04, 8'h10, 8'h38, 8'h20, 8'h40, 8'h89};
  case (t.sub)
    CXS_B_NOCRD: begin              // use every credit, then one more flit
      link_up();
      while (crd > 0 && to < cfg.timeout_cycles) begin flit(8'h00, 32'h0, 32'h0, 0); to++; end
      raw(1, 0, 8'h09);
      bus_idle();
    end
    CXS_B_CNTL: begin
      link_up();
      flit(bc[t.seed[6:4]], t.seed, ~t.seed, 0);
      bus_idle();
    end
    CXS_B_STATE: begin              // outside the link: in STOP, or in ACTIVATE
      link_down();
      if (t.seed[1]) raw(!t.seed[0], t.seed[0], 8'h09);
      else begin
        vif.drv_cb.cxsactivereq <= 1'b1; req_d = 1;
        raw(!t.seed[0], t.seed[0], 8'h09);
      end
      bus_idle();
      link_up();
    end
    CXS_B_RTN: begin                // return every credit, then one more
      link_up();
      while (crd > 0 && to < cfg.timeout_cycles) begin vif.drv_cb.cxscrdrtn <= 1'b1; crd--; tick(); to++; end
      raw(0, 1, 8'h00);
    end
  endcase
endtask""",
    drv_bg="""
forever begin
  tick();
  if (pend && !busy) begin
    p_age++;
    if (p_age >= 2) begin busy = 1; flush_pend(); busy = 0; end
  end
end""",
    drv_idle="""
vif.drv_cb.cxsvalid <= 1'b0; vif.drv_cb.cxsdata <= '0; vif.drv_cb.cxscntl <= '0; vif.drv_cb.cxslast <= 1'b0;
vif.drv_cb.cxscrdrtn <= 1'b0; vif.drv_cb.cxsactivereq <= 1'b0;
req_d = 0; crd = 0; pend = 0; busy = 0;
""",
    drv_item="""
while (busy) tick();
busy = 1;
case (t.kind)
  CXS_PKT:   send_pkt(t);
  CXS_BAD:   begin flush_pend(); bad(t); end
  CXS_DEACT: begin link_down(); repeat (t.gap) tick(); end
  default:   ;
endcase
busy = 0;
""",
    mon_desc="packets rebuilt from the flits and paired with the word port; error reports with the bus "
             "context of their clock; link cycles down to STOP",
    mon_members="""cxs_transaction pq[$];     // packets in START order, until terminated and output
cxs_transaction cur;       // packet open on the bus (also while being discarded)
cxs_transaction lk;        // link cycle since CXSACTIVEREQ rose
int unsigned crd = 0, plen = 0;
bit disc = 0, req_p = 0, ack_p = 0;
// bus context of the clock before, for the error port
bit p_ok = 0, p_valid, p_last, p_rtn, p_ack, p_open, p_disc;
bit [7:0] p_cntl, p_exp;
bit [3:0] p_crd;
bit [4:0] p_plen;""",
    mon_tasks="""
function void drain();
  while (pq.size() != 0 && pq[0].in_done && pq[0].out_done) publish(pq.pop_front());
endfunction""",
    mon_run="""
forever begin
  @(vif.mon_cb);
  if (vif.mon_cb.rst_n !== 1'b1) begin
    pq.delete(); cur = null; lk = null; crd = 0; plen = 0; disc = 0; req_p = 0; ack_p = 0; p_ok = 0;
    continue;
  end
  // ---- error port: reports the clock before
  if (p_ok && (p_exp != 0 || vif.mon_cb.err_valid)) begin
    cxs_transaction e = cxs_transaction::type_id::create("t");
    e.kind = CXS_EREP; e.e_valid = p_valid; e.e_cntl = p_cntl; e.e_last = p_last; e.e_rtn = p_rtn;
    e.e_ack = p_ack; e.e_crd = p_crd; e.e_open = p_open; e.e_disc = p_disc; e.e_plen = p_plen;
    e.mask = vif.mon_cb.err_valid ? vif.mon_cb.err_mask : 8'h0;
    publish(e);
  end
  // ---- word port: the oldest packet not fully output
  if (vif.mon_cb.pk_valid) begin
    cxs_transaction o;
    foreach (pq[i]) if (!pq[i].out_done) begin o = pq[i]; break; end
    if (o == null) `uvm_error("MON", "CXS word on the packet port with no packet outstanding")
    else if (vif.mon_cb.pk_abort) begin
      if (vif.mon_cb.pk_sop || !vif.mon_cb.pk_eop) o.out_ok = 0;
      o.out_abort = 1; o.out_err = vif.mon_cb.pk_err; o.out_done = 1;
    end else begin
      if (vif.mon_cb.pk_sop != (o.out_data.size() == 0)) o.out_ok = 0;
      o.out_data.push_back(vif.mon_cb.pk_data);
      if (vif.mon_cb.pk_eop) begin o.out_err = vif.mon_cb.pk_err; o.out_done = 1; end
      else if (vif.mon_cb.pk_err) o.out_ok = 0;
    end
    drain();
  end
  // ---- this clock's flit / credit return
  begin
    bit v = vif.mon_cb.cxsvalid, rt = vif.mon_cb.cxscrdrtn, ack = vif.mon_cb.cxsactiveack;
    bit req = vif.mon_cb.cxsactivereq;
    bit [7:0] c = vif.mon_cb.cxscntl;
    bit cons = v && crd != 0, rt_ok, en0 = 0;
    p_ok = 1; p_valid = v; p_cntl = v ? c : 8'h0; p_last = v && vif.mon_cb.cxslast; p_rtn = rt; p_ack = ack;
    p_crd = 4'(crd); p_open = (cur != null); p_disc = disc; p_plen = 5'(plen);
    p_exp = cxs_err_mask(p_valid, p_cntl, p_last, p_rtn, p_ack, p_crd, p_open, p_disc, p_plen);
    if (cons && ack && cxs_cntl_ok(c)) begin
      for (int s = 0; s < 2; s++) begin
        if (cxs_st(c, s)) begin
          if (cur != null) begin cur.mal = 1; cur.in_done = 1; end
          cur = cxs_transaction::type_id::create("t");
          cur.kind = CXS_PKT; cur.out_ok = 1; cur.merged = (s == 1) && en0;
          plen = 0; disc = 0;
          pq.push_back(cur);
        end
        if (cur != null) begin
          cur.data.push_back(vif.mon_cb.cxsdata[32 * s +: 32]);
          if (!disc) begin if (plen == CXS_MAX_WORDS) disc = 1; else plen++; end
          if (cxs_en(c, s)) begin
            cur.eerr = cxs_ee(c, s); cur.mal = 0; cur.in_done = 1; cur = null; disc = 0;
            if (s == 0) en0 = 1;
          end
        end
      end
      drain();
    end
    // credits
    rt_ok = rt && (crd - int'(cons)) > 0;
    crd = crd + int'(vif.mon_cb.cxscrdgnt) - int'(cons) - int'(rt_ok);
    if (crd > CXS_MAX_CRD) `uvm_error("MON", $sformatf("CXS receiver granted %0d credits", crd))
    // link cycle
    if (req && !req_p) begin lk = cxs_transaction::type_id::create("t"); lk.kind = CXS_LINK; end
    if (lk != null) begin
      if (req && !ack) lk.dly++;
      if (!req && ack && rt_ok) lk.nrtn++;
      if (!req && ack && v) lk.nflit++;
      if (vif.mon_cb.cxsdeacthint) lk.hint = 1;
      if (!ack && ack_p && !req) begin lk.crd_end = 4'(crd); publish(lk); lk = null; end
    end
    req_p = req; ack_p = ack;
  end
end
""",
    predict="""
case (t.kind)
  CXS_PKT: begin
    int unsigned n = t.data.size();
    t.out_data.delete();
    for (int unsigned i = 0; i < n && i < CXS_MAX_WORDS; i++) t.out_data.push_back(t.data[i]);
    t.out_abort = (n > CXS_MAX_WORDS) || t.mal == 1;
    t.out_err = t.out_abort ? 1'b1 : t.eerr;
    t.out_ok = 1;
  end
  CXS_EREP:  t.mask = cxs_err_mask(t.e_valid, t.e_cntl, t.e_last, t.e_rtn, t.e_ack, t.e_crd, t.e_open, t.e_disc, t.e_plen);
  CXS_LINK: t.crd_end = 0;
  default:  ;
endcase
""",
    pair_skip="t.kind != CXS_PKT",
    checks="""
if (t.kind == CXS_PKT && t.data.size() == 0) fail(t, "packet with no words");
if (t.kind == CXS_LINK && (t.dly < 1 || t.dly > 4)) fail(t, $sformatf("ACTIVATE took %0d clocks", t.dly));
""",
    coverage="""
cp_kind   : coverpoint tr.kind { bins pkt = {CXS_PKT}; bins err = {CXS_EREP}; bins link = {CXS_LINK}; }
cp_len    : coverpoint tr.nw() iff (tr.kind == CXS_PKT) { bins one = {1}; bins two = {2}; bins mid = {[3:15]};
                                                                bins max = {16}; bins over = {[17:32]}; }
cp_term   : coverpoint {tr.out_abort, tr.out_err} iff (tr.kind == CXS_PKT) { bins ok = {2'b00}; bins eerr = {2'b01};
                                                                             bins abort = {2'b11}; }
cp_merged : coverpoint tr.merged iff (tr.kind == CXS_PKT) { bins merged = {1}; bins alone = {0}; }
cp_nocrd  : coverpoint tr.mask[CXS_E_NOCRD]  iff (tr.kind == CXS_EREP) { bins hit = {1}; }
cp_state  : coverpoint tr.mask[CXS_E_STATE]  iff (tr.kind == CXS_EREP) { bins hit = {1}; }
cp_cntl   : coverpoint tr.mask[CXS_E_CNTL]   iff (tr.kind == CXS_EREP) { bins hit = {1}; }
cp_abort  : coverpoint tr.mask[CXS_E_ABORT]  iff (tr.kind == CXS_EREP) { bins hit = {1}; }
cp_orphan : coverpoint tr.mask[CXS_E_ORPHAN] iff (tr.kind == CXS_EREP) { bins hit = {1}; }
cp_long   : coverpoint tr.mask[CXS_E_LONG]   iff (tr.kind == CXS_EREP) { bins hit = {1}; }
cp_rtn    : coverpoint tr.mask[CXS_E_RTN]    iff (tr.kind == CXS_EREP) { bins hit = {1}; }
cp_last   : coverpoint tr.mask[CXS_E_LAST]   iff (tr.kind == CXS_EREP) { bins hit = {1}; }
cp_dly    : coverpoint tr.dly iff (tr.kind == CXS_LINK) { bins d[] = {[1:4]}; }
cp_hint   : coverpoint tr.hint iff (tr.kind == CXS_LINK) { bins hinted = {1}; bins asked = {0}; }
cp_rtnd   : coverpoint tr.nrtn iff (tr.kind == CXS_LINK) { bins none = {0}; bins some = {[1:7]}; bins all = {[8:$]}; }
""",
    directed="""
// single-slot, two-slot, packed pairs, every END error position
t = item(); t.fill(1, 32'h11); send(t);
t = item(); t.fill(2, 32'h12); send(t);
t = item(); t.fill(1, 32'h13); t.pack = 1; send(t);          // slot 1 after the END in slot 0
t = item(); t.fill(1, 32'h14); t.pack = 1; t.eerr = 1; send(t);
t = item(); t.fill(3, 32'h15); t.pack = 1; send(t);
t = item(); t.fill(5, 32'h16); t.eerr = 1; send(t);
t = item(); t.fill(2, 32'h17); t.eerr = 1; send(t);
// 16 words, 17 and 20 words (cut), one ended by the next START, long one ended by START
t = item(); t.fill(16, 32'h21); send(t);
t = item(); t.fill(17, 32'h22); send(t);
t = item(); t.fill(20, 32'h23); t.eerr = 1; send(t);
t = item(); t.fill(4, 32'h24); t.mal = 1; send(t);
t = item(); t.fill(3, 32'h25); t.mal = 1; t.pack = 1; send(t);
t = item(); t.fill(18, 32'h26); t.mal = 1; send(t);
t = item(); t.fill(1, 32'h27); t.mal = 1; send(t);
// no START (orphan END), CXSLAST inside a packet
t = item(); t.fill(3, 32'h31); t.mal = 2; send(t);
t = item(); t.fill(6, 32'h32); t.lasterr = 1; send(t);
t = item(); t.fill(2, 32'h33); t.seed = 32'h8; send(t);      // CXSLAST on the closing flit
// error injection
for (int i = 0; i < 4; i++) begin t = item(); t.kind = CXS_BAD; t.sub = CXS_B_NOCRD + i; t.seed = 32'h10 * i; send(t); end
for (int i = 0; i < 4; i++) begin t = item(); t.kind = CXS_BAD; t.sub = CXS_B_STATE; t.seed = i; send(t); end
for (int i = 0; i < 8; i++) begin t = item(); t.kind = CXS_BAD; t.sub = CXS_B_CNTL; t.seed = 32'h10 * i; send(t); end
// deactivation by request and by CXSDEACTHINT, a burst of credits
t = item(); t.kind = CXS_DEACT; t.gap = 3; send(t);
t = item(); t.fill(2, 32'h41); send(t);
t = item(); t.fill(1, 32'h42); t.gap = 30; send(t);         // CXSDEACTHINT during the gap
t = item(); t.fill(2, 32'h43); send(t);
for (int i = 0; i < 24; i++) begin t = item(); t.fill(1 + i % 3, 32'h50 + i); t.pack = 1; send(t); end
t = item(); t.kind = CXS_DEACT; t.gap = 2; send(t);
""",
    drain_ns=4000,
    model=MODEL,
    sva=SVA,
    smoke=SMOKE,
)
