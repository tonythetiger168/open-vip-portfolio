# ACE-Lite master (AMBA AXI and ACE Protocol Specification, ACE-Lite):
# read and write channels with AxSNOOP / AxDOMAIN / AxBAR / AxCACHE,
# ReadNoSnoop / ReadOnce / WriteNoSnoop / WriteUnique / WriteLineUnique,
# the cache maintenance operations CleanShared / CleanInvalid / MakeInvalid,
# and read + write barrier pairs.
#
# tb/top_tb.sv ace_lite_model (interconnect port with a shareable-domain cache):
#   * byte address[11:0], 64-bit data; 0x000-0x3FF is 128 words of memory
#     (16 lines of 64 bytes), every other address answers DECERR beat by beat.
#   * the interconnect keeps a copy of each line for the Inner / Outer
#     shareable domain: WriteUnique / WriteLineUnique allocate the line (copied
#     from memory) and make it dirty, ReadOnce reads the copy when the line is
#     valid, CleanShared writes a dirty line back (it stays valid and clean),
#     CleanInvalid writes back and invalidates, MakeInvalid invalidates without
#     writing back. Non-shareable and System transactions (ReadNoSnoop /
#     WriteNoSnoop) go to memory and do not look at the copy.
#   * SLVERR for encodings the interconnect does not accept: reserved AxSNOOP,
#     a CMO in the System domain, WriteLineUnique outside Inner / Outer,
#     shareable without AxCACHE[1] (modifiable), System with AxCACHE[3:2] set,
#     FIXED or reserved bursts, WRAP of a length other than 2/4/8/16, a barrier
#     with AxSNOOP / AxLEN set or not INCR. Such a transaction changes nothing.
#   * a CMO and a barrier return one R beat (RLAST); a write barrier has no W
#     data. A barrier on one channel waits (AxREADY low) until the other
#     channel offers a barrier too; both are taken in the same clock.
#   * up to four transactions queued (AW before AR in the same clock), executed
#     one at a time in acceptance order: so responses come back in order and
#     every read sees all earlier writes. An LFSR adds AxREADY / WREADY wait
#     states and RVALID gaps; RVALID / BVALID are held until RREADY / BREADY.
from _lib import wait_cb

MODEL = """
module ace_lite_model (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        awvalid,
  input  logic [3:0]  awid,
  input  logic [11:0] awaddr,
  input  logic [3:0]  awlen,
  input  logic [1:0]  awburst,
  input  logic [3:0]  awcache,
  input  logic [2:0]  awsnoop,
  input  logic [1:0]  awdomain,
  input  logic [1:0]  awbar,
  output logic        awready,
  input  logic        wvalid,
  input  logic [63:0] wdata,
  input  logic [7:0]  wstrb,
  input  logic        wlast,
  output logic        wready,
  output logic        bvalid,
  output logic [3:0]  bid,
  output logic [1:0]  bresp,
  input  logic        bready,
  input  logic        arvalid,
  input  logic [3:0]  arid,
  input  logic [11:0] araddr,
  input  logic [3:0]  arlen,
  input  logic [1:0]  arburst,
  input  logic [3:0]  arcache,
  input  logic [3:0]  arsnoop,
  input  logic [1:0]  ardomain,
  input  logic [1:0]  arbar,
  output logic        arready,
  output logic        rvalid,
  output logic [3:0]  rid,
  output logic [63:0] rdata,
  output logic [1:0]  rresp,
  output logic        rlast,
  input  logic        rready
);
  localparam logic [3:0] OP_RNS = 4'd0, OP_RONCE = 4'd1, OP_CS = 4'd2, OP_CI = 4'd3, OP_MI = 4'd4,
                         OP_WNS = 4'd5, OP_WU = 4'd6, OP_WLU = 4'd7, OP_BAR = 4'd8, OP_ERR = 4'd9;
  localparam logic [2:0] S_IDLE = 3'd0, S_WDATA = 3'd1, S_WRESP = 3'd2, S_RDATA = 3'd3, S_BAR = 3'd4;

  logic [63:0] mem  [0:127];
  logic [63:0] cdat [0:127];          // shareable-domain copy of each line
  logic        cv   [0:15];           // copy valid
  logic        cd   [0:15];           // copy dirty
  // transaction queue, in acceptance order
  logic        q_wr  [0:3];
  logic        q_bar [0:3];
  logic [3:0]  q_op  [0:3];
  logic [3:0]  q_id  [0:3];
  logic [11:0] q_a   [0:3];
  logic [3:0]  q_len [0:3];
  logic [1:0]  q_bt  [0:3];
  logic [1:0]  wp, rp, hp;
  logic [2:0]  cnt, npop, nacc;
  logic [2:0]  st;
  logic [3:0]  beat, pb;
  logic        wdec;                  // a write beat hit an undecoded address
  logic [7:0]  lfsr;
  logic        stall, aw_acc, ar_acc, gap;
  logic [11:0] wa, ra;
  logic [6:0]  ln;                    // word index of the line base
  logic [63:0] base, merged;

  function automatic logic cache_ok(input logic [1:0] dom, input logic [3:0] c);
    if (dom == 2'b01 || dom == 2'b10) cache_ok = c[1];
    else if (dom == 2'b11)            cache_ok = (c[3:2] == 2'b00);
    else                              cache_ok = 1'b1;
  endfunction
  function automatic logic burst_ok(input logic [1:0] bt, input logic [3:0] len);
    burst_ok = (bt == 2'b01) || (bt == 2'b10 && (len == 4'd1 || len == 4'd3 || len == 4'd7 || len == 4'd15));
  endfunction
  function automatic logic [3:0] rd_op(input logic [3:0] sn, input logic [1:0] dom, input logic [1:0] bar,
                                       input logic [3:0] c, input logic [3:0] len, input logic [1:0] bt);
    if (bar[0])                                 rd_op = (sn == 4'd0 && len == 4'd0 && bt == 2'b01) ? OP_BAR : OP_ERR;
    else if (!cache_ok(dom, c) || !burst_ok(bt, len)) rd_op = OP_ERR;
    else if (sn == 4'd0)                        rd_op = (dom == 2'b01 || dom == 2'b10) ? OP_RONCE : OP_RNS;
    else if (dom == 2'b11)                      rd_op = OP_ERR;
    else if (sn == 4'd8)                        rd_op = OP_CS;
    else if (sn == 4'd9)                        rd_op = OP_CI;
    else if (sn == 4'd13)                       rd_op = OP_MI;
    else                                        rd_op = OP_ERR;
  endfunction
  function automatic logic [3:0] wr_op(input logic [2:0] sn, input logic [1:0] dom, input logic [1:0] bar,
                                       input logic [3:0] c, input logic [3:0] len, input logic [1:0] bt);
    if (bar[0])                                 wr_op = (sn == 3'd0 && len == 4'd0 && bt == 2'b01) ? OP_BAR : OP_ERR;
    else if (!cache_ok(dom, c) || !burst_ok(bt, len)) wr_op = OP_ERR;
    else if (sn == 3'd0)                        wr_op = (dom == 2'b01 || dom == 2'b10) ? OP_WU : OP_WNS;
    else if (sn == 3'd1 && (dom == 2'b01 || dom == 2'b10)) wr_op = OP_WLU;
    else                                        wr_op = OP_ERR;
  endfunction
  // address of beat i: INCR from the aligned start, WRAP inside (len + 1) * 8 bytes
  function automatic logic [11:0] baddr(input logic [11:0] a, input logic [3:0] len, input logic [1:0] bt,
                                        input logic [3:0] i);
    logic [11:0] m, s;
    m = {5'h0, len, 3'b111};
    s = {a[11:3], 3'b000} + {5'h0, i, 3'b000};
    baddr = (bt == 2'b10) ? (({a[11:3], 3'b000} & ~m) | (s & m)) : s;
  endfunction
  function automatic logic is_cmo(input logic [3:0] op);
    is_cmo = (op == OP_CS || op == OP_CI || op == OP_MI);
  endfunction

  assign stall  = (lfsr[1:0] == 2'b00);
  assign awready = rst_n && !stall && (awbar[0] ? (arvalid && arbar[0] && cnt <= 3'd2) : (cnt <= 3'd3));
  assign aw_acc = awvalid && awready;
  assign arready = rst_n && !stall && (arbar[0] ? (awvalid && awbar[0] && cnt <= 3'd2)
                                               : ((cnt + {2'b0, aw_acc}) <= 3'd3));
  assign ar_acc = arvalid && arready;
  assign wready = rst_n && (st == S_WDATA) && !(lfsr[2] && lfsr[5]);
  assign gap    = lfsr[3] && lfsr[6];
  assign wa     = baddr(q_a[rp], q_len[rp], q_bt[rp], beat);

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < 128; i++) begin mem[i] <= 64'h0; cdat[i] <= 64'h0; end
      for (int i = 0; i < 16; i++) begin cv[i] <= 1'b0; cd[i] <= 1'b0; end
      for (int i = 0; i < 4; i++) begin
        q_wr[i] <= 1'b0; q_bar[i] <= 1'b0; q_op[i] <= 4'd0; q_id[i] <= 4'd0;
        q_a[i] <= 12'h0; q_len[i] <= 4'd0; q_bt[i] <= 2'b00;
      end
      wp <= 2'd0; rp <= 2'd0; cnt <= 3'd0; st <= S_IDLE; beat <= 4'd0; wdec <= 1'b0; lfsr <= 8'hA7;
      bvalid <= 1'b0; bid <= 4'd0; bresp <= 2'b00;
      rvalid <= 1'b0; rid <= 4'd0; rdata <= 64'h0; rresp <= 2'b00; rlast <= 1'b0;
    end else begin
      lfsr <= {lfsr[6:0], lfsr[7] ^ lfsr[5] ^ lfsr[4] ^ lfsr[3]};
      npop = 3'd0;
      // ---- accept: AW first, then AR (a barrier pair takes two entries in one clock)
      if (aw_acc) begin
        q_wr[wp] <= 1'b1; q_bar[wp] <= awbar[0]; q_id[wp] <= awid; q_a[wp] <= awaddr; q_len[wp] <= awlen;
        q_bt[wp] <= awburst; q_op[wp] <= wr_op(awsnoop, awdomain, awbar, awcache, awlen, awburst);
      end
      hp = wp + {1'b0, aw_acc};
      if (ar_acc) begin
        q_wr[hp] <= 1'b0; q_bar[hp] <= arbar[0]; q_id[hp] <= arid; q_a[hp] <= araddr; q_len[hp] <= arlen;
        q_bt[hp] <= arburst; q_op[hp] <= rd_op(arsnoop, ardomain, arbar, arcache, arlen, arburst);
      end
      nacc = {2'b0, aw_acc} + {2'b0, ar_acc};
      wp <= wp + nacc[1:0];
      // ---- execute the head transaction
      case (st)
        S_IDLE: if (cnt != 3'd0) begin
          beat <= 4'd0; wdec <= 1'b0;
          if (q_bar[rp]) begin
            // write barrier, its read barrier is the next entry
            st <= S_BAR;
            bvalid <= 1'b1; bid <= q_id[rp]; bresp <= (q_op[rp] == OP_BAR) ? 2'b00 : 2'b10;
            rvalid <= 1'b1; rid <= q_id[rp + 2'd1]; rdata <= 64'h0; rlast <= 1'b1;
            rresp <= (q_op[rp + 2'd1] == OP_BAR) ? 2'b00 : 2'b10;
          end else if (q_wr[rp]) st <= S_WDATA;
          else st <= S_RDATA;
        end
        S_WDATA: if (wvalid && wready) begin
          if (wa[11:10] != 2'b00) wdec <= 1'b1;
          else if (q_op[rp] == OP_WNS) begin
            for (int b = 0; b < 8; b++) if (wstrb[b]) mem[wa[9:3]][8 * b +: 8] <= wdata[8 * b +: 8];
          end else if (q_op[rp] == OP_WU || q_op[rp] == OP_WLU) begin
            ln = {wa[9:6], 3'b000};
            for (int j = 0; j < 8; j++) begin
              base = cv[wa[9:6]] ? cdat[ln + j[6:0]] : mem[ln + j[6:0]];
              merged = base;
              if (j[2:0] == wa[5:3]) for (int b = 0; b < 8; b++) if (wstrb[b]) merged[8 * b +: 8] = wdata[8 * b +: 8];
              cdat[ln + j[6:0]] <= merged;
            end
            cv[wa[9:6]] <= 1'b1; cd[wa[9:6]] <= 1'b1;
          end
          if (beat == q_len[rp]) begin
            st <= S_WRESP; bvalid <= 1'b1; bid <= q_id[rp];
            bresp <= (q_op[rp] == OP_ERR) ? 2'b10 : (wdec || wa[11:10] != 2'b00) ? 2'b11 : 2'b00;
          end else beat <= beat + 4'd1;
        end
        S_WRESP: if (bready) begin
          bvalid <= 1'b0; st <= S_IDLE; npop = 3'd1;
        end
        S_RDATA: begin
          if (rvalid && rready && rlast) begin
            rvalid <= 1'b0; rlast <= 1'b0; st <= S_IDLE; npop = 3'd1;
            // cache maintenance takes effect with its response
            ra = baddr(q_a[rp], q_len[rp], q_bt[rp], 4'd0);
            ln = {ra[9:6], 3'b000};
            if (ra[11:10] == 2'b00 && is_cmo(q_op[rp])) begin
              if (cd[ra[9:6]] && q_op[rp] != OP_MI)
                for (int j = 0; j < 8; j++) mem[ln + j[6:0]] <= cdat[ln + j[6:0]];
              cd[ra[9:6]] <= 1'b0;
              if (q_op[rp] != OP_CS) cv[ra[9:6]] <= 1'b0;
            end
          end else if (!rvalid || rready) begin
            pb = (rvalid && rready) ? beat + 4'd1 : beat;
            beat <= pb;
            if (gap) rvalid <= 1'b0;
            else begin
              ra = baddr(q_a[rp], q_len[rp], q_bt[rp], pb);
              rvalid <= 1'b1; rid <= q_id[rp];
              rlast <= is_cmo(q_op[rp]) || pb == q_len[rp];
              if (q_op[rp] == OP_ERR)          begin rresp <= 2'b10; rdata <= 64'h0; end
              else if (ra[11:10] != 2'b00)     begin rresp <= 2'b11; rdata <= 64'h0; end
              else begin
                rresp <= 2'b00;
                if (q_op[rp] == OP_RNS)        rdata <= mem[ra[9:3]];
                else if (q_op[rp] == OP_RONCE) rdata <= cv[ra[9:6]] ? cdat[ra[9:3]] : mem[ra[9:3]];
                else                           rdata <= 64'h0;
              end
            end
          end
        end
        S_BAR: begin
          if (bready) bvalid <= 1'b0;
          if (rready) begin rvalid <= 1'b0; rlast <= 1'b0; end
          if ((!bvalid || bready) && (!rvalid || rready)) begin st <= S_IDLE; npop = 3'd2; end
        end
        default: st <= S_IDLE;
      endcase
      rp  <= rp + npop[1:0];
      cnt <= cnt + nacc - npop;
    end
  end
endmodule
"""

SVA = """
// no X on the interconnect's outputs out of reset
assert property (@(posedge clk) disable iff (!rst_n) !$isunknown({awready, arready, wready, bvalid, rvalid}))
  else $error("ACE-Lite: X on a READY / VALID output");
assert property (@(posedge clk) disable iff (!rst_n) rvalid |-> !$isunknown({rid, rdata, rresp, rlast}))
  else $error("ACE-Lite: X on R with RVALID");
assert property (@(posedge clk) disable iff (!rst_n) bvalid |-> !$isunknown({bid, bresp}))
  else $error("ACE-Lite: X on B with BVALID");
// master: request channels held until the handshake
assert property (@(posedge clk) disable iff (!rst_n) awvalid && !awready |=>
                 awvalid && $stable({awid, awaddr, awlen, awburst, awcache, awsnoop, awdomain, awbar}))
  else $error("ACE-Lite: AW changed or dropped before AWREADY");
assert property (@(posedge clk) disable iff (!rst_n) arvalid && !arready |=>
                 arvalid && $stable({arid, araddr, arlen, arburst, arcache, arsnoop, ardomain, arbar}))
  else $error("ACE-Lite: AR changed or dropped before ARREADY");
assert property (@(posedge clk) disable iff (!rst_n) wvalid && !wready |=> wvalid && $stable({wdata, wstrb, wlast}))
  else $error("ACE-Lite: W changed or dropped before WREADY");
// slave: response channels held until the handshake
assert property (@(posedge clk) disable iff (!rst_n) rvalid && !rready |=> rvalid && $stable({rid, rdata, rresp, rlast}))
  else $error("ACE-Lite: R changed or dropped before RREADY");
assert property (@(posedge clk) disable iff (!rst_n) bvalid && !bready |=> bvalid && $stable({bid, bresp}))
  else $error("ACE-Lite: B changed or dropped before BREADY");
// ACE-Lite request rules
assert property (@(posedge clk) disable iff (!rst_n) awvalid && awbar[0] |-> awlen == 4'd0 && awsnoop == 3'd0 && awburst == 2'b01)
  else $error("ACE-Lite: write barrier with AWLEN / AWSNOOP set or not INCR");
assert property (@(posedge clk) disable iff (!rst_n) arvalid && arbar[0] |-> arlen == 4'd0 && arsnoop == 4'd0 && arburst == 2'b01)
  else $error("ACE-Lite: read barrier with ARLEN / ARSNOOP set or not INCR");
assert property (@(posedge clk) disable iff (!rst_n) awvalid && !awbar[0] && awsnoop == 3'd1 |->
                 awlen == 4'd7 && awaddr[5:0] == 6'h0 && (awdomain == 2'b01 || awdomain == 2'b10))
  else $error("ACE-Lite: WriteLineUnique must be one shareable 64-byte line");
assert property (@(posedge clk) disable iff (!rst_n)
                 arvalid && !arbar[0] && (arsnoop == 4'd8 || arsnoop == 4'd9 || arsnoop == 4'd13) |->
                 arlen == 4'd7 && araddr[5:0] == 6'h0 && ardomain != 2'b11)
  else $error("ACE-Lite: cache maintenance must be one 64-byte line outside the System domain");
assert property (@(posedge clk) disable iff (!rst_n) awvalid && (awdomain == 2'b01 || awdomain == 2'b10) |-> awcache[1])
  else $error("ACE-Lite: shareable write that is not modifiable (AWCACHE[1])");
assert property (@(posedge clk) disable iff (!rst_n) arvalid && (ardomain == 2'b01 || ardomain == 2'b10) |-> arcache[1])
  else $error("ACE-Lite: shareable read that is not modifiable (ARCACHE[1])");
assert property (@(posedge clk) disable iff (!rst_n) awvalid && !awbar[0] && awburst == 2'b01 |->
                 {1'b0, awaddr} + {5'h0, awlen, 3'b000} <= 13'hFF8)
  else $error("ACE-Lite: write burst crosses the 4 KB boundary");
assert property (@(posedge clk) disable iff (!rst_n) arvalid && !arbar[0] && arburst == 2'b01 |->
                 {1'b0, araddr} + {5'h0, arlen, 3'b000} <= 13'hFF8)
  else $error("ACE-Lite: read burst crosses the 4 KB boundary");
cover property (@(posedge clk) disable iff (!rst_n) awvalid && awready && awbar[0] && arvalid && arready && arbar[0]);
cover property (@(posedge clk) disable iff (!rst_n) rvalid && rready && rlast && rresp == 2'b10);
cover property (@(posedge clk) disable iff (!rst_n) arvalid && arready && arsnoop == 4'd13);
cover property (@(posedge clk) disable iff (!rst_n) awvalid && awready && awsnoop == 3'd1);
cover property (@(posedge clk) disable iff (!rst_n) rvalid && !rready ##1 rvalid && rready);
"""

SMOKE = """
int checks = 0;
int fails  = 0;

logic clk = 1'b0;
logic rst_n = 1'b0;
logic        awvalid = 0, wvalid = 0, wlast = 0, bready = 1, arvalid = 0, rready = 1;
logic [3:0]  awid = 0, awlen = 0, awcache = 0, arid = 0, arlen = 0, arcache = 0, arsnoop = 0;
logic [11:0] awaddr = 0, araddr = 0;
logic [1:0]  awburst = 1, awdomain = 0, awbar = 0, arburst = 1, ardomain = 0, arbar = 0;
logic [2:0]  awsnoop = 0;
logic [63:0] wdata = 0;
logic [7:0]  wstrb = 0;
wire         awready, wready, bvalid, arready, rvalid, rlast;
wire  [3:0]  bid, rid;
wire  [1:0]  bresp, rresp;
wire  [63:0] rdata;

always #5 clk = ~clk;

ace_lite_model u_dut (.clk(clk), .rst_n(rst_n),
  .awvalid(awvalid), .awid(awid), .awaddr(awaddr), .awlen(awlen), .awburst(awburst), .awcache(awcache),
  .awsnoop(awsnoop), .awdomain(awdomain), .awbar(awbar), .awready(awready),
  .wvalid(wvalid), .wdata(wdata), .wstrb(wstrb), .wlast(wlast), .wready(wready),
  .bvalid(bvalid), .bid(bid), .bresp(bresp), .bready(bready),
  .arvalid(arvalid), .arid(arid), .araddr(araddr), .arlen(arlen), .arburst(arburst), .arcache(arcache),
  .arsnoop(arsnoop), .ardomain(ardomain), .arbar(arbar), .arready(arready),
  .rvalid(rvalid), .rid(rid), .rdata(rdata), .rresp(rresp), .rlast(rlast), .rready(rready));

task automatic chk(input bit ok, input string msg);
  checks++;
  if (!ok) begin fails++; $display("  [FAIL] %s", msg); end
endtask

// response logs, filled at every posedge
logic [63:0] r_data [0:511];
logic [1:0]  r_rsp  [0:511];
logic [3:0]  r_id   [0:511];
logic        r_last [0:511];
logic [1:0]  b_rsp  [0:127];
logic [3:0]  b_id   [0:127];
int nr = 0, nb = 0, n_awwait = 0, n_arwait = 0, n_wwait = 0, n_rgap = 0, rv_hold_bad = 0;
logic [63:0] rd_prev;
logic        rv_prev = 0, rr_prev = 0;
always @(posedge clk) begin
  if (rvalid && rready) begin
    r_data[nr % 512] = rdata; r_rsp[nr % 512] = rresp; r_id[nr % 512] = rid; r_last[nr % 512] = rlast; nr++;
  end
  if (bvalid && bready) begin b_rsp[nb % 128] = bresp; b_id[nb % 128] = bid; nb++; end
  if (awvalid && !awready) n_awwait++;
  if (arvalid && !arready) n_arwait++;
  if (wvalid && !wready) n_wwait++;
  if (rv_prev && !rr_prev && (!rvalid || rdata != rd_prev)) rv_hold_bad++;
  rv_prev = rvalid; rr_prev = rready; rd_prev = rdata;
end

task automatic idle(input int n); repeat (n) @(negedge clk); endtask
// hold the request until a clock edge that samples READY high
task automatic aw_go(input logic [3:0] id, input logic [11:0] a, input logic [3:0] len, input logic [1:0] bt,
                     input logic [3:0] c, input logic [2:0] sn, input logic [1:0] dom, input logic [1:0] bar);
  bit acc;
  awvalid = 1; awid = id; awaddr = a; awlen = len; awburst = bt; awcache = c; awsnoop = sn; awdomain = dom; awbar = bar;
  do begin @(posedge clk); acc = awready; @(negedge clk); end while (!acc);
  awvalid = 0; awbar = 0;
endtask
task automatic ar_go(input logic [3:0] id, input logic [11:0] a, input logic [3:0] len, input logic [1:0] bt,
                     input logic [3:0] c, input logic [3:0] sn, input logic [1:0] dom, input logic [1:0] bar);
  bit acc;
  arvalid = 1; arid = id; araddr = a; arlen = len; arburst = bt; arcache = c; arsnoop = sn; ardomain = dom; arbar = bar;
  do begin @(posedge clk); acc = arready; @(negedge clk); end while (!acc);
  arvalid = 0; arbar = 0;
endtask
// W beats: data d + beat number, strobes s (same on every beat)
task automatic w_go(input logic [3:0] len, input logic [63:0] d, input logic [7:0] s);
  bit acc;
  for (int i = 0; i <= len; i++) begin
    wvalid = 1; wdata = d + i; wstrb = s; wlast = (i == len);
    do begin @(posedge clk); acc = wready; @(negedge clk); end while (!acc);
  end
  wvalid = 0; wlast = 0;
endtask
int r0, b0;
task automatic wait_r(input int k);
  int t = 0;
  while (nr < r0 + k && t < 400) begin @(negedge clk); t++; end
  chk(nr >= r0 + k, $sformatf("%0d R beats arrived", k));
endtask
task automatic wait_b(input int k);
  int t = 0;
  while (nb < b0 + k && t < 400) begin @(negedge clk); t++; end
  chk(nb >= b0 + k, $sformatf("%0d B responses arrived", k));
endtask
// one write transaction with its response, one read transaction with all its beats
task automatic wr(input logic [11:0] a, input logic [3:0] len, input logic [1:0] bt, input logic [3:0] c,
                  input logic [2:0] sn, input logic [1:0] dom, input logic [63:0] d, input logic [7:0] s);
  b0 = nb; aw_go(4'h3, a, len, bt, c, sn, dom, 2'b00); w_go(len, d, s); wait_b(1);
endtask
task automatic rd(input logic [11:0] a, input logic [3:0] len, input logic [1:0] bt, input logic [3:0] c,
                  input logic [3:0] sn, input logic [1:0] dom, input int beats);
  r0 = nr; ar_go(4'h5, a, len, bt, c, sn, dom, 2'b00); wait_r(beats);
endtask
// expected beats: data base + i, response, RLAST on the last beat only
function automatic bit beats_ok(input int n, input logic [63:0] d0, input logic [1:0] rs);
  beats_ok = 1;
  for (int i = 0; i < n; i++)
    if (r_data[(r0 + i) % 512] != d0 + i || r_rsp[(r0 + i) % 512] != rs || r_last[(r0 + i) % 512] != (i == n - 1))
      beats_ok = 0;
endfunction

localparam logic [3:0] C_DEV = 4'b0000, C_NC = 4'b0010, C_WB = 4'b1111;
localparam logic [1:0] D_NSH = 2'b00, D_ISH = 2'b01, D_OSH = 2'b10, D_SYS = 2'b11;
localparam logic [1:0] INCR = 2'b01, WRAP = 2'b10;

initial begin
  idle(3);
  chk(!awready && !arready && !wready && !bvalid && !rvalid, "idle in reset");
  @(negedge clk); rst_n = 1; idle(2);

  // ---- WriteNoSnoop / ReadNoSnoop
  wr(12'h010, 0, INCR, C_NC, 3'd0, D_NSH, 64'h1111_2222_3333_4444, 8'hFF);
  chk(b_rsp[b0 % 128] == 2'b00 && b_id[b0 % 128] == 4'h3, "WriteNoSnoop: BRESP OKAY, BID");
  rd(12'h010, 0, INCR, C_NC, 4'd0, D_NSH, 1);
  chk(beats_ok(1, 64'h1111_2222_3333_4444, 2'b00) && r_id[r0 % 512] == 4'h5, "ReadNoSnoop: data, RID, RLAST");
  wr(12'h010, 0, INCR, C_DEV, 3'd0, D_SYS, 64'hAAAA_BBBB_CCCC_DDDD, 8'b0101_0001);
  rd(12'h010, 0, INCR, C_DEV, 4'd0, D_SYS, 1);
  chk(beats_ok(1, 64'h11AA_22BB_3333_44DD, 2'b00), $sformatf("System-domain write strobes (%h)", r_data[r0 % 512]));
  wr(12'h140, 0, INCR, C_NC, 3'd0, D_NSH, 64'h1400, 8'hFF);
  // 8-beat INCR burst, read back as ReadNoSnoop and as ReadOnce (no copy yet: memory)
  wr(12'h100, 7, INCR, C_WB, 3'd0, D_NSH, 64'hA5A5_A5A5_0000_0100, 8'hFF);
  rd(12'h100, 7, INCR, C_WB, 4'd0, D_NSH, 8);
  chk(beats_ok(8, 64'hA5A5_A5A5_0000_0100, 2'b00), "8-beat INCR burst");
  rd(12'h100, 7, INCR, C_WB, 4'd0, D_ISH, 8);
  chk(beats_ok(8, 64'hA5A5_A5A5_0000_0100, 2'b00), "ReadOnce of a line with no copy reads memory");

  // ---- WriteUnique: the copy is dirty, memory unchanged until a clean
  wr(12'h108, 1, INCR, C_WB, 3'd0, D_ISH, 64'h5500, 8'h0F);
  chk(b_rsp[b0 % 128] == 2'b00, "WriteUnique OKAY");
  rd(12'h100, 3, INCR, C_WB, 4'd0, D_OSH, 4);
  chk(r_data[r0 % 512] == 64'hA5A5_A5A5_0000_0100 && r_data[(r0 + 1) % 512] == 64'hA5A5_A5A5_0000_5500 &&
      r_data[(r0 + 2) % 512] == 64'hA5A5_A5A5_0000_5501 && r_data[(r0 + 3) % 512] == 64'hA5A5_A5A5_0000_0103,
      "ReadOnce sees the merged copy (line filled from memory)");
  rd(12'h108, 0, INCR, C_WB, 4'd0, D_NSH, 1);
  chk(r_data[r0 % 512] == 64'hA5A5_A5A5_0000_0101, "ReadNoSnoop still reads memory (copy not written back)");
  // CleanShared: one beat, data 0, memory updated, copy stays valid
  rd(12'h100, 7, INCR, C_WB, 4'd8, D_ISH, 1); idle(4);
  chk(nr == r0 + 1 && r_last[r0 % 512] && r_rsp[r0 % 512] == 2'b00 && r_data[r0 % 512] == 64'h0,
      "CleanShared: a single R beat with RLAST");
  rd(12'h108, 0, INCR, C_WB, 4'd0, D_NSH, 1);
  chk(r_data[r0 % 512] == 64'hA5A5_A5A5_0000_5500, "CleanShared wrote the dirty line back");
  rd(12'h140, 0, INCR, C_WB, 4'd0, D_NSH, 1);
  chk(r_data[r0 % 512] == 64'h1400, "the write back stopped at the end of the line");
  wr(12'h110, 0, INCR, C_WB, 3'd0, D_NSH, 64'h7777, 8'hFF);
  rd(12'h110, 0, INCR, C_WB, 4'd0, D_ISH, 1);
  chk(r_data[r0 % 512] == 64'hA5A5_A5A5_0000_5501, "after CleanShared the clean copy is still read by ReadOnce");
  // CleanInvalid: write back, then the copy is gone
  wr(12'h118, 0, INCR, C_WB, 3'd0, D_ISH, 64'h9999, 8'h03);
  rd(12'h100, 7, INCR, C_WB, 4'd9, D_OSH, 1);
  chk(r_last[r0 % 512] && r_rsp[r0 % 512] == 2'b00, "CleanInvalid: one beat OKAY");
  rd(12'h110, 1, INCR, C_WB, 4'd0, D_ISH, 2);
  chk(r_data[r0 % 512] == 64'hA5A5_A5A5_0000_5501 && r_data[(r0 + 1) % 512] == 64'hA5A5_A5A5_0000_9999,
      "CleanInvalid wrote back the dirty copy; ReadOnce now reads memory");
  // MakeInvalid: the dirty copy is dropped without a write back
  wr(12'h140, 0, INCR, C_WB, 3'd0, D_ISH, 64'hDEAD, 8'hFF);
  rd(12'h140, 0, INCR, C_WB, 4'd0, D_ISH, 1);
  chk(r_data[r0 % 512] == 64'hDEAD, "WriteUnique to a new line");
  rd(12'h140, 7, INCR, C_WB, 4'd13, D_NSH, 1);
  chk(r_last[r0 % 512] && r_rsp[r0 % 512] == 2'b00, "MakeInvalid: one beat OKAY");
  rd(12'h140, 0, INCR, C_WB, 4'd0, D_ISH, 1);
  chk(r_data[r0 % 512] == 64'h1400, "MakeInvalid discarded the dirty data (memory value again)");
  // WriteLineUnique: a whole line, then ReadOnce
  wr(12'h180, 7, INCR, C_WB, 3'd1, D_OSH, 64'hF000, 8'hFF);
  chk(b_rsp[b0 % 128] == 2'b00, "WriteLineUnique OKAY");
  rd(12'h180, 7, INCR, C_WB, 4'd0, D_ISH, 8);
  chk(beats_ok(8, 64'hF000, 2'b00), "ReadOnce of the WriteLineUnique line");
  rd(12'h180, 0, INCR, C_WB, 4'd0, D_NSH, 1);
  chk(r_data[r0 % 512] == 64'h0, "WriteLineUnique stays in the copy");

  // ---- WRAP bursts
  wr(12'h200, 7, INCR, C_NC, 3'd0, D_NSH, 64'h20, 8'hFF);
  rd(12'h218, 3, WRAP, C_NC, 4'd0, D_NSH, 4);
  chk(r_data[r0 % 512] == 64'h23 && r_data[(r0 + 1) % 512] == 64'h20 && r_data[(r0 + 2) % 512] == 64'h21 &&
      r_data[(r0 + 3) % 512] == 64'h22 && r_last[(r0 + 3) % 512], "WRAP4 read from 0x218 wraps at 32 bytes");
  wr(12'h228, 1, WRAP, C_NC, 3'd0, D_NSH, 64'h80, 8'hFF);
  rd(12'h220, 1, INCR, C_NC, 4'd0, D_NSH, 2);
  chk(r_data[r0 % 512] == 64'h81 && r_data[(r0 + 1) % 512] == 64'h80, "WRAP2 write from 0x228");
  rd(12'h230, 15, WRAP, C_NC, 4'd0, D_NSH, 16);
  chk(r_data[r0 % 512] == 64'h26 && r_data[(r0 + 2) % 512] == 64'h0 && r_data[(r0 + 10) % 512] == 64'h20,
      "WRAP16 from 0x230 wraps at 128 bytes");

  // ---- encodings the interconnect does not accept: SLVERR, no change
  rd(12'h010, 1, INCR, C_NC, 4'd1, D_NSH, 2);
  chk(r_rsp[r0 % 512] == 2'b10 && r_rsp[(r0 + 1) % 512] == 2'b10 && r_data[r0 % 512] == 0 && r_last[(r0 + 1) % 512],
      "reserved ARSNOOP: SLVERR on every beat");
  rd(12'h100, 7, INCR, C_NC, 4'd8, D_SYS, 8);
  chk(r_rsp[r0 % 512] == 2'b10 && r_rsp[(r0 + 7) % 512] == 2'b10 && r_last[(r0 + 7) % 512] && !r_last[r0 % 512],
      "CleanShared in the System domain: rejected, SLVERR on all ARLEN + 1 beats");
  rd(12'h010, 0, INCR, C_NC, 4'd0, D_SYS, 1);
  chk(r_rsp[r0 % 512] == 2'b00, "ReadNoSnoop in the System domain with Normal Non-cacheable is OKAY");
  rd(12'h010, 0, INCR, C_WB, 4'd0, D_SYS, 1);
  chk(r_rsp[r0 % 512] == 2'b10, "System domain with a cacheable AxCACHE: SLVERR");
  rd(12'h010, 0, INCR, C_DEV, 4'd0, D_ISH, 1);
  chk(r_rsp[r0 % 512] == 2'b10, "ReadOnce with Device AxCACHE: SLVERR");
  rd(12'h010, 2, WRAP, C_NC, 4'd0, D_NSH, 3);
  chk(r_rsp[r0 % 512] == 2'b10 && r_last[(r0 + 2) % 512], "WRAP of 3 beats: SLVERR");
  rd(12'h010, 0, 2'b00, C_NC, 4'd0, D_NSH, 1);
  chk(r_rsp[r0 % 512] == 2'b10, "FIXED burst: SLVERR");
  wr(12'h010, 7, INCR, C_NC, 3'd1, D_NSH, 64'h1, 8'hFF);
  chk(b_rsp[b0 % 128] == 2'b10, "WriteLineUnique in the Non-shareable domain: SLVERR");
  wr(12'h010, 0, INCR, C_NC, 3'd2, D_ISH, 64'h1, 8'hFF);
  chk(b_rsp[b0 % 128] == 2'b10, "reserved AWSNOOP: SLVERR");
  wr(12'h010, 0, INCR, C_DEV, 3'd0, D_OSH, 64'h1, 8'hFF);
  chk(b_rsp[b0 % 128] == 2'b10, "WriteUnique with Device AxCACHE: SLVERR");
  wr(12'h010, 0, 2'b11, C_NC, 3'd0, D_NSH, 64'h1, 8'hFF);
  chk(b_rsp[b0 % 128] == 2'b10, "reserved burst: SLVERR");
  rd(12'h010, 0, INCR, C_NC, 4'd0, D_NSH, 1);
  chk(r_data[r0 % 512] == 64'h11AA_22BB_3333_44DD, "the rejected writes changed nothing");

  // ---- DECERR beat by beat
  rd(12'h400, 0, INCR, C_NC, 4'd0, D_NSH, 1);
  chk(r_rsp[r0 % 512] == 2'b11 && r_data[r0 % 512] == 0, "read at 0x400: DECERR");
  rd(12'h3F8, 1, INCR, C_NC, 4'd0, D_NSH, 2);
  chk(r_rsp[r0 % 512] == 2'b00 && r_rsp[(r0 + 1) % 512] == 2'b11, "burst from 0x3F8: OKAY then DECERR");
  wr(12'h3F8, 1, INCR, C_NC, 3'd0, D_NSH, 64'h3F80, 8'hFF);
  chk(b_rsp[b0 % 128] == 2'b11, "write burst into 0x400: BRESP DECERR");
  rd(12'h3F8, 0, INCR, C_NC, 4'd0, D_NSH, 1);
  chk(r_data[r0 % 512] == 64'h3F80, "its in-range beat was written");
  wr(12'hC00, 0, INCR, C_WB, 3'd0, D_ISH, 64'h1, 8'hFF);
  chk(b_rsp[b0 % 128] == 2'b11, "WriteUnique at 0xC00: DECERR");
  rd(12'h800, 7, INCR, C_WB, 4'd9, D_ISH, 1);
  chk(r_rsp[r0 % 512] == 2'b11 && r_last[r0 % 512], "CleanInvalid at 0x800: DECERR, one beat");
  rd(12'h000, 0, INCR, C_WB, 4'd0, D_ISH, 1);
  chk(r_data[r0 % 512] == 64'h0, "the undecoded writes did not alias line 0");

  // ---- barrier pairs
  begin : bar
    int t = 0;
    r0 = nr; b0 = nb;
    awvalid = 1; awid = 4'h9; awaddr = 0; awlen = 0; awburst = INCR; awsnoop = 0; awdomain = D_ISH; awbar = 2'b01;
    idle(3);
    chk(!awready, "a write barrier waits for its read barrier");
    rd(12'h010, 0, INCR, C_NC, 4'd0, D_NSH, 1);
    chk(!awready && r_data[r0 % 512] == 64'h11AA_22BB_3333_44DD, "a normal read passes the waiting write barrier");
    r0 = nr;
    arvalid = 1; arid = 4'h9; araddr = 0; arlen = 0; arburst = INCR; arsnoop = 0; ardomain = D_ISH; arbar = 2'b01;
    while (!(awready && arready) && t < 50) begin #1; if (!(awready && arready)) @(negedge clk); t++; end
    chk(awready && arready, "both barriers taken in the same clock");
    @(negedge clk); awvalid = 0; arvalid = 0; awbar = 0; arbar = 0;
    wait_r(1); wait_b(1);
    chk(r_last[r0 % 512] && r_rsp[r0 % 512] == 0 && r_id[r0 % 512] == 4'h9 && b_id[b0 % 128] == 4'h9 &&
        b_rsp[b0 % 128] == 0, "barrier responses: one R beat, one B, OKAY");
    // a synchronisation barrier with a length: SLVERR on both
    r0 = nr; b0 = nb;
    awvalid = 1; awid = 4'h2; awlen = 1; awbar = 2'b11; arvalid = 1; arid = 4'h2; arlen = 0; arbar = 2'b11;
    t = 0;
    while (!(awready && arready) && t < 50) begin #1; if (!(awready && arready)) @(negedge clk); t++; end
    @(negedge clk); awvalid = 0; arvalid = 0; awbar = 0; arbar = 0; awlen = 0;
    wait_r(1); wait_b(1);
    chk(b_rsp[b0 % 128] == 2'b10 && r_rsp[r0 % 512] == 2'b00, "barrier with AWLEN 1: SLVERR on B only");
    // a read barrier with a length: SLVERR on R only
    r0 = nr; b0 = nb;
    awvalid = 1; awid = 4'h3; awlen = 0; awbar = 2'b01; arvalid = 1; arid = 4'h3; arlen = 1; arbar = 2'b01;
    t = 0;
    while (!(awready && arready) && t < 50) begin #1; if (!(awready && arready)) @(negedge clk); t++; end
    @(negedge clk); awvalid = 0; arvalid = 0; awbar = 0; arbar = 0; arlen = 0;
    wait_r(1); wait_b(1);
    chk(b_rsp[b0 % 128] == 2'b00 && r_rsp[r0 % 512] == 2'b10 && r_last[r0 % 512], "barrier with ARLEN 1: SLVERR on R only");
    // a read barrier alone waits for its write barrier
    arvalid = 1; arid = 4'h4; araddr = 0; arlen = 0; arburst = INCR; arsnoop = 0; ardomain = D_ISH; arbar = 2'b01;
    idle(4);
    chk(!arready, "a read barrier waits for its write barrier");
    r0 = nr; b0 = nb;
    awvalid = 1; awid = 4'h4; awaddr = 0; awlen = 0; awburst = INCR; awsnoop = 0; awdomain = D_ISH; awbar = 2'b01;
    t = 0;
    while (!(awready && arready) && t < 50) begin #1; if (!(awready && arready)) @(negedge clk); t++; end
    @(negedge clk); awvalid = 0; arvalid = 0; awbar = 0; arbar = 0;
    wait_r(1); wait_b(1);
    chk(b_rsp[b0 % 128] == 2'b00 && r_rsp[r0 % 512] == 2'b00, "then the pair goes through");
    // R of a barrier held back: the next read waits behind it
    r0 = nr; b0 = nb; rready = 0;
    awvalid = 1; awid = 4'hB; awbar = 2'b01; arvalid = 1; arid = 4'hB; arbar = 2'b01;
    t = 0;
    while (!(awready && arready) && t < 50) begin #1; if (!(awready && arready)) @(negedge clk); t++; end
    @(negedge clk); awvalid = 0; arvalid = 0; awbar = 0; arbar = 0;
    ar_go(4'hC, 12'h010, 1, INCR, C_NC, 4'd0, D_NSH, 2'b00);
    idle(6);
    chk(nb == b0 + 1 && nr == r0, "barrier B taken, its R held");
    rready = 1; wait_r(3);
    chk(r_id[r0 % 512] == 4'hB && r_last[r0 % 512] && r_id[(r0 + 1) % 512] == 4'hC &&
        r_data[(r0 + 1) % 512] == 64'h11AA_22BB_3333_44DD && r_last[(r0 + 2) % 512], "then the read behind it, both beats");
  end

  // ---- queue: four transactions in flight, the fifth waits; responses in order
  begin : pipe
    int t = 0;
    r0 = nr; b0 = nb;
    rready = 0; bready = 0;
    ar_go(4'h1, 12'h100, 3, INCR, C_NC, 4'd0, D_NSH, 2'b00);
    ar_go(4'h2, 12'h180, 0, INCR, C_WB, 4'd0, D_ISH, 2'b00);
    ar_go(4'h3, 12'h010, 0, INCR, C_NC, 4'd0, D_NSH, 2'b00);
    ar_go(4'h4, 12'h3F8, 0, INCR, C_NC, 4'd0, D_NSH, 2'b00);
    arvalid = 1; arid = 4'h6; araddr = 12'h200; arlen = 0; arsnoop = 0; ardomain = D_NSH; arbar = 0;
    idle(4);
    chk(!arready, "the fifth transaction waits while four are queued");
    chk(rvalid && rid == 4'h1, "first read presented");
    idle(3);
    chk(rvalid && rid == 4'h1 && rv_hold_bad == 0, "RVALID / RDATA held while RREADY is low");
    rready = 1;
    while (!arready && t < 50) begin @(negedge clk); t++; end
    @(negedge clk); arvalid = 0;
    wait_r(8);
    chk(r_id[r0 % 512] == 1 && r_id[(r0 + 3) % 512] == 1 && r_last[(r0 + 3) % 512] && r_id[(r0 + 4) % 512] == 2 &&
        r_id[(r0 + 5) % 512] == 3 && r_id[(r0 + 6) % 512] == 4 && r_id[(r0 + 7) % 512] == 6, "responses in order");
    chk(r_data[(r0 + 4) % 512] == 64'hF000 && r_data[(r0 + 5) % 512] == 64'h11AA_22BB_3333_44DD &&
        r_data[(r0 + 6) % 512] == 64'h3F80 && r_data[(r0 + 7) % 512] == 64'h20, "pipelined read data");
    // a read queued behind a write sees the written data
    aw_go(4'h7, 12'h300, 0, INCR, C_NC, 3'd0, D_NSH, 2'b00);
    ar_go(4'h8, 12'h300, 0, INCR, C_NC, 4'd0, D_NSH, 2'b00);
    w_go(0, 64'h3000, 8'hFF);
    bready = 1; wait_b(1); r0 = nr - 0; t = 0;
    while (!rvalid && t < 50) begin @(negedge clk); t++; end
    chk(rdata == 64'h3000 && rid == 4'h8, "a read queued after a write returns the new data");
  end
  idle(10);
  chk(n_awwait == 19 && n_arwait == 45 && n_wwait == 35 && rv_hold_bad == 0,
      $sformatf("wait states AW %0d AR %0d W %0d", n_awwait, n_arwait, n_wwait));

  // ---- reset in the middle of a read burst (line 0 has a dirty copy)
  wr(12'h000, 0, INCR, C_WB, 3'd0, D_ISH, 64'h0BAD, 8'hFF);
  rready = 0;
  ar_go(4'h1, 12'h100, 7, INCR, C_NC, 4'd0, D_NSH, 2'b00);
  idle(3);
  @(negedge clk); rst_n = 0; idle(2);
  chk(!rvalid && !bvalid && !awready && !arready, "reset clears the responses");
  rst_n = 1; rready = 1; idle(2);
  rd(12'h100, 0, INCR, C_NC, 4'd0, D_NSH, 1);
  chk(r_data[r0 % 512] == 64'h0, "reset clears the memory");
  rd(12'h180, 0, INCR, C_WB, 4'd0, D_ISH, 1);
  chk(r_data[r0 % 512] == 64'h0, "reset clears the copies");
  wr(12'h000, 0, INCR, C_NC, 3'd0, D_NSH, 64'h0600D, 8'hFF);
  rd(12'h000, 0, INCR, C_WB, 4'd0, D_ISH, 1);
  chk(r_data[r0 % 512] == 64'h0600D, "no copy of line 0 after reset: ReadOnce reads memory");
  wr(12'h1C0, 0, INCR, C_NC, 3'd0, D_NSH, 64'h1C0, 8'hFF);
  rd(12'h1C0, 7, INCR, C_WB, 4'd8, D_ISH, 1);
  rd(12'h1C0, 0, INCR, C_WB, 4'd0, D_NSH, 1);
  chk(r_data[r0 % 512] == 64'h1C0, "no dirty copy after reset: CleanShared writes nothing back");
  rd(12'h1C0, 0, INCR, C_WB, 4'd0, D_OSH, 1);
  chk(r_data[r0 % 512] == 64'h1C0, "and ReadOnce reads memory");

  if (fails == 0) $display("FUNC_PASS checks=%0d", checks);
  else            $display("FUNC_FAIL checks=%0d fails=%0d", checks, fails);
  $finish;
end

initial begin
  #800000;
  $display("FUNC_FAIL timeout");
  $finish;
end
"""

PORTS = [
    ("in", "logic", "awvalid"), ("in", "logic [3:0]", "awid"), ("in", "logic [11:0]", "awaddr"),
    ("in", "logic [3:0]", "awlen"), ("in", "logic [1:0]", "awburst"), ("in", "logic [3:0]", "awcache"),
    ("in", "logic [2:0]", "awsnoop"), ("in", "logic [1:0]", "awdomain"), ("in", "logic [1:0]", "awbar"),
    ("out", "logic", "awready"),
    ("in", "logic", "wvalid"), ("in", "logic [63:0]", "wdata"), ("in", "logic [7:0]", "wstrb"), ("in", "logic", "wlast"),
    ("out", "logic", "wready"),
    ("out", "logic", "bvalid"), ("out", "logic [3:0]", "bid"), ("out", "logic [1:0]", "bresp"), ("in", "logic", "bready"),
    ("in", "logic", "arvalid"), ("in", "logic [3:0]", "arid"), ("in", "logic [11:0]", "araddr"),
    ("in", "logic [3:0]", "arlen"), ("in", "logic [1:0]", "arburst"), ("in", "logic [3:0]", "arcache"),
    ("in", "logic [3:0]", "arsnoop"), ("in", "logic [1:0]", "ardomain"), ("in", "logic [1:0]", "arbar"),
    ("out", "logic", "arready"),
    ("out", "logic", "rvalid"), ("out", "logic [3:0]", "rid"), ("out", "logic [63:0]", "rdata"),
    ("out", "logic [1:0]", "rresp"), ("out", "logic", "rlast"), ("in", "logic", "rready"),
]

SPEC = dict(
    vip="ACE_Lite-UVM-VIP", p="ace_lite", P="ACE-Lite", dir="ace_lite", family="AMBA",
    desc="ARM ACE-Lite master VIP: AxSNOOP / AxDOMAIN / AxBAR / AxCACHE on read and write channels, "
         "ReadNoSnoop / ReadOnce / WriteNoSnoop / WriteUnique / WriteLineUnique, the cache maintenance "
         "operations CleanShared / CleanInvalid / MakeInvalid, and read + write barrier pairs.",
    about="""
The DUT model is an interconnect port with a copy of each line for the shareable
domain: WriteUnique and WriteLineUnique make the copy dirty, ReadOnce reads it,
CleanShared / CleanInvalid write it back and MakeInvalid drops it, while
Non-shareable and System transactions go straight to memory. It answers SLVERR
for encodings it does not accept (reserved AxSNOOP, a CMO in the System domain,
WriteLineUnique outside the shareable domains, AxCACHE that does not suit the
domain, FIXED bursts, illegal WRAP lengths, malformed barriers) and DECERR beat
by beat outside its 1 KB of memory. A barrier on one channel waits for its
partner on the other. The scoreboard keeps its own memory and line copies and
predicts every read beat, the beat count, RLAST and every response. The SVA
checks the AXI handshake rules on all five channels and the ACE-Lite request
rules (barrier, WriteLineUnique and CMO shape, AxCACHE vs AxDOMAIN, 4 KB).""",
    timeout=400,
    ports=PORTS,
    defs="""
// operation decoded from AxSNOOP / AxDOMAIN / AxBAR / AxCACHE / burst
localparam int unsigned ACE_RNS = 0, ACE_RONCE = 1, ACE_CS = 2, ACE_CI = 3, ACE_MI = 4,
                        ACE_WNS = 5, ACE_WU = 6, ACE_WLU = 7, ACE_BAR = 8, ACE_ERR = 9;
// transaction kinds
localparam bit [1:0] ACE_READ = 2'd0, ACE_WRITE = 2'd1, ACE_BARRIER = 2'd2;
""",
    cfg="""int unsigned rready_pct = 80;   // RREADY / BREADY probability (back-pressure)""",
    fields=[
        ("bit [1:0]", "kind", "req", "norand"),          # ACE_READ / ACE_WRITE / ACE_BARRIER (AW + AR pair)
        ("bit [3:0]", "id", "req"),
        ("bit [11:0]", "addr", "req", "norand"),
        ("bit [3:0]", "len", "req", "norand"),
        ("bit [1:0]", "burst", "req", "norand"),
        ("bit [3:0]", "cache", "req", "norand"),
        ("bit [3:0]", "snoop", "req", "norand"),         # ARSNOOP, or AWSNOOP in [2:0]
        ("bit [1:0]", "domain", "req", "norand"),
        ("bit", "bar1", "req", "norand"),                # AxBAR[1]: synchronisation barrier
        ("bit [1023:0]", "wdata", "req", "norand"),   # beat i at [64i+63:64i]
        ("bit [127:0]", "wstrb", "req", "norand"),    # beat i at [8i+7:8i]
        ("bit [1023:0]", "rdata", "rsp"),
        ("bit [31:0]", "resp", "rsp"),         # read: beat i at [2i+1:2i]; write [1:0]; barrier B [1:0], R [3:2]
        ("bit [4:0]", "nbeats", "rsp"),        # R beats of a read, W beats of a write, 1 for a barrier
        ("bit [3:0]", "rspid", "rsp"),         # RID / BID
        ("bit", "fmt_ok", "rsp"),              # RID constant over the burst, WLAST on the last beat only, barrier pair alike
        ("int unsigned", "nresp", "info"),     # monitor: responses a barrier pair still waits for
        ("bit [3:0]", "op", "info", "rand"),   # selector for the random mix
        ("bit [2:0]", "gap", "info", "rand"),
        ("bit", "dec", "info", "rand"),
        ("bit [1:0]", "r_dom", "info", "rand"),
        ("bit [3:0]", "r_cache", "info", "rand"),
        ("bit [3:0]", "r_len", "info", "rand"),
        ("bit", "r_wrap", "info", "rand"),
        ("bit", "r_bar1", "info", "rand"),
        ("bit [11:0]", "r_addr", "info", "rand"),        # pick an undecoded address
        ("bit [31:0]", "seed", "info", "rand"),
    ],
    # Verilator returned success from randomize() with the shape constraints
    # violated, so only the selectors are randomised and post_randomize()
    # builds a legal (or deliberately rejected) transaction from them.
    constraints="""
constraint c_op  { op dist { ACE_RNS := 3, ACE_RONCE := 4, ACE_CS := 1, ACE_CI := 1, ACE_MI := 1,
                             ACE_WNS := 3, ACE_WU := 4, ACE_WLU := 2, ACE_BAR := 1, ACE_ERR := 1 }; }
constraint c_dec { dec dist { 0 := 15, 1 := 1 }; }
constraint c_gap { gap dist { 0 := 4, [1:7] :/ 1 }; }
""",
    tr_functions="""
// the transaction from the random selectors, then write data from the seed
// (beats 0..len, strobes random, full for WriteLineUnique)
function void post_randomize();
  bit [3:0] c_sh [8]  = '{4'b0010, 4'b0011, 4'b0110, 4'b0111, 4'b1010, 4'b1011, 4'b1110, 4'b1111};
  bit [3:0] c_sys [4] = '{4'b0000, 4'b0001, 4'b0010, 4'b0011};
  bit [3:0] c_any [10] = '{4'b0000, 4'b0001, 4'b0010, 4'b0011, 4'b0110, 4'b0111, 4'b1010, 4'b1011, 4'b1110, 4'b1111};
  bit [31:0] x = seed | 32'h1;
  if (op > ACE_ERR) op = ACE_RNS;
  kind = (op <= ACE_MI) ? ACE_READ : (op <= ACE_WLU) ? ACE_WRITE : (op == ACE_BAR) ? ACE_BARRIER
       : (x[0] ? ACE_WRITE : ACE_READ);
  case (op)
    ACE_CS:  snoop = 8;
    ACE_CI:  snoop = 9;
    ACE_MI:  snoop = 13;
    ACE_WLU: snoop = 1;
    ACE_ERR: snoop = (kind == ACE_READ) ? 4'(1 + x[3:1] % 7) : 4'(2 + x[3:1] % 6);
    default: snoop = 0;
  endcase
  case (op)
    ACE_RNS, ACE_WNS:            domain = r_dom[0] ? 2'b11 : 2'b00;
    ACE_RONCE, ACE_WU, ACE_WLU:  domain = r_dom[0] ? 2'b10 : 2'b01;
    ACE_CS, ACE_CI, ACE_MI:      domain = (r_dom == 2'b11) ? 2'b01 : r_dom;
    default:                     domain = r_dom;
  endcase
  if (domain == 2'b01 || domain == 2'b10) cache = c_sh[r_cache % 8];
  else if (domain == 2'b11)              cache = c_sys[r_cache % 4];
  else                                   cache = c_any[r_cache % 10];
  bar1 = 0;
  if (kind == ACE_BARRIER) begin
    len = 0; burst = 2'b01; addr = 0; cache = 4'b0010; bar1 = r_bar1;
  end else begin
    if (op inside {ACE_CS, ACE_CI, ACE_MI, ACE_WLU}) begin
      len = 7; burst = 2'b01; addr = {r_addr[11:6], 6'h0};
    end else begin
      burst = r_wrap ? 2'b10 : 2'b01;
      len = r_wrap ? ((r_len[1:0] == 0) ? 4'd1 : (r_len[1:0] == 1) ? 4'd3 : (r_len[1:0] == 2) ? 4'd7 : 4'd15) : r_len;
      addr = {r_addr[11:3], 3'b000};
    end
    if (!dec) addr[11:10] = 2'b00;
    else if (addr[11:10] == 2'b00) addr[11:10] = 2'b01;
    if (burst == 2'b01 && 13'(addr) + 13'(8 * len) > 13'hFF8) addr = 12'hFF8 - 12'(8 * len);
  end
  wdata = 0; wstrb = 0;
  if (kind == ACE_WRITE)
    for (int i = 0; i <= len; i++) begin
      x ^= x << 13; x ^= x >> 17; x ^= x << 5;
      wdata[64 * i +: 64] = {x, ~x ^ 32'(i)};
      wstrb[8 * i +: 8] = (snoop == 1 || x[9:8] != 0) ? 8'hFF : x[7:0];
    end
endfunction

// decoded operation (as the interconnect model sees it)
function int unsigned opc();
  bit sh = (domain == 2'b01 || domain == 2'b10);
  bit cok = sh ? cache[1] : (domain == 2'b11) ? (cache[3:2] == 2'b00) : 1'b1;
  bit bok = (burst == 2'b01) || (burst == 2'b10 && len inside {1, 3, 7, 15});
  if (kind == ACE_BARRIER) return ACE_BAR;
  if (!cok || !bok) return ACE_ERR;
  if (kind == ACE_READ) begin
    if (snoop == 0) return sh ? ACE_RONCE : ACE_RNS;
    if (domain == 2'b11) return ACE_ERR;
    case (snoop) 8: return ACE_CS; 9: return ACE_CI; 13: return ACE_MI; default: return ACE_ERR; endcase
  end
  if (snoop == 0) return sh ? ACE_WU : ACE_WNS;
  if (snoop == 1 && sh) return ACE_WLU;
  return ACE_ERR;
endfunction

// byte address of beat i (INCR from the aligned start, WRAP in (len + 1) * 8 bytes)
function bit [11:0] baddr(int unsigned i);
  bit [11:0] m = {5'h0, len, 3'b111};
  bit [11:0] s = {addr[11:3], 3'b000} + 12'(8 * i);
  return (burst == 2'b10) ? (({addr[11:3], 3'b000} & ~m) | (s & m)) : s;
endfunction
""",
    drv_rsp=False,
    drv_desc="AW then W beats for a write, AR for a read (responses are not awaited, up to four in flight), "
             "AW + AR together for a barrier pair; random BREADY / RREADY",
    drv_bg="""
forever begin
  @(vif.drv_cb);
  vif.drv_cb.bready <= ($urandom_range(99) < cfg.rready_pct);
  vif.drv_cb.rready <= ($urandom_range(99) < cfg.rready_pct);
end""",
    drv_idle="""
vif.drv_cb.awvalid <= 1'b0; vif.drv_cb.awid <= '0; vif.drv_cb.awaddr <= '0; vif.drv_cb.awlen <= '0;
vif.drv_cb.awburst <= 2'b01; vif.drv_cb.awcache <= '0; vif.drv_cb.awsnoop <= '0; vif.drv_cb.awdomain <= '0;
vif.drv_cb.awbar <= '0;
vif.drv_cb.wvalid <= 1'b0; vif.drv_cb.wdata <= '0; vif.drv_cb.wstrb <= '0; vif.drv_cb.wlast <= 1'b0;
vif.drv_cb.bready <= 1'b1;
vif.drv_cb.arvalid <= 1'b0; vif.drv_cb.arid <= '0; vif.drv_cb.araddr <= '0; vif.drv_cb.arlen <= '0;
vif.drv_cb.arburst <= 2'b01; vif.drv_cb.arcache <= '0; vif.drv_cb.arsnoop <= '0; vif.drv_cb.ardomain <= '0;
vif.drv_cb.arbar <= '0;
vif.drv_cb.rready <= 1'b1;
""",
    drv_item="""
repeat (t.gap) @(vif.drv_cb);
if (t.kind != ACE_READ) begin
  vif.drv_cb.awvalid <= 1'b1; vif.drv_cb.awid <= t.id; vif.drv_cb.awaddr <= t.addr; vif.drv_cb.awlen <= t.len;
  vif.drv_cb.awburst <= t.burst; vif.drv_cb.awcache <= t.cache; vif.drv_cb.awsnoop <= t.snoop[2:0];
  vif.drv_cb.awdomain <= t.domain; vif.drv_cb.awbar <= {t.bar1, t.kind == ACE_BARRIER};
end
if (t.kind != ACE_WRITE) begin
  vif.drv_cb.arvalid <= 1'b1; vif.drv_cb.arid <= t.id; vif.drv_cb.araddr <= t.addr; vif.drv_cb.arlen <= t.len;
  vif.drv_cb.arburst <= t.burst; vif.drv_cb.arcache <= t.cache; vif.drv_cb.arsnoop <= t.snoop;
  vif.drv_cb.ardomain <= t.domain; vif.drv_cb.arbar <= {t.bar1, t.kind == ACE_BARRIER};
end
begin
  bit aw_done = (t.kind == ACE_READ), ar_done = (t.kind == ACE_WRITE);
  int unsigned to = 0;
  while (!(aw_done && ar_done) && to < cfg.timeout_cycles) begin
    @(vif.drv_cb); to++;
    if (!aw_done && vif.drv_cb.awready === 1'b1) begin aw_done = 1; vif.drv_cb.awvalid <= 1'b0; vif.drv_cb.awbar <= '0; end
    if (!ar_done && vif.drv_cb.arready === 1'b1) begin ar_done = 1; vif.drv_cb.arvalid <= 1'b0; vif.drv_cb.arbar <= '0; end
  end
  if (!(aw_done && ar_done)) `uvm_error("TIMEOUT", "ACE-Lite: AWREADY / ARREADY not seen")
end
if (t.kind == ACE_WRITE)
  for (int i = 0; i <= t.len; i++) begin
    vif.drv_cb.wvalid <= 1'b1; vif.drv_cb.wdata <= t.wdata[64 * i +: 64]; vif.drv_cb.wstrb <= t.wstrb[8 * i +: 8];
    vif.drv_cb.wlast <= (i == t.len);
""" + "\n".join("    " + l for l in wait_cb("vif.drv_cb.wready === 1'b1", "ACE-Lite WREADY").splitlines()) + """
    vif.drv_cb.wvalid <= 1'b0; vif.drv_cb.wlast <= 1'b0;
  end
""",
    mon_desc="AW / AR requests in acceptance order, W beats in AW order, completed by B, the last R beat, "
             "or both responses of a barrier pair",
    mon_members="""ace_lite_transaction aw_q[$], ar_q[$], wq[$];   // waiting for B / R / W data
int unsigned wbeat = 0, rbeat = 0;""",
    mon_run="""
forever begin
  @(vif.mon_cb);
  if (vif.mon_cb.rst_n !== 1'b1) begin aw_q.delete(); ar_q.delete(); wq.delete(); wbeat = 0; rbeat = 0; continue; end
  // responses first: a response never answers a request of the same clock
  if (vif.mon_cb.bvalid && vif.mon_cb.bready) begin
    if (aw_q.size() == 0) `uvm_error("MON", "ACE-Lite B response with no write outstanding")
    else begin
      ace_lite_transaction o = aw_q.pop_front();
      if (o.kind == ACE_BARRIER) begin
        o.resp[1:0] = vif.mon_cb.bresp; o.rspid = vif.mon_cb.bid;
        if (--o.nresp == 0) publish(o);
      end else begin
        if (wq.size() != 0 && wq[0] == o) `uvm_error("MON", "ACE-Lite B response before the last W beat")
        o.resp = {30'h0, vif.mon_cb.bresp}; o.rspid = vif.mon_cb.bid;
        publish(o);
      end
    end
  end
  if (vif.mon_cb.rvalid && vif.mon_cb.rready) begin
    if (ar_q.size() == 0) `uvm_error("MON", "ACE-Lite R beat with no read outstanding")
    else begin
      ace_lite_transaction o = ar_q[0];
      if (o.kind == ACE_BARRIER) begin
        o.resp[3:2] = vif.mon_cb.rresp;
        if (!vif.mon_cb.rlast || vif.mon_cb.rid != o.id) o.fmt_ok = 0;
        void'(ar_q.pop_front());
        if (--o.nresp == 0) publish(o);
      end else begin
        if (rbeat < 16) begin
          o.rdata[64 * rbeat +: 64] = vif.mon_cb.rdata; o.resp[2 * rbeat +: 2] = vif.mon_cb.rresp;
        end
        if (rbeat == 0) o.rspid = vif.mon_cb.rid;
        else if (vif.mon_cb.rid != o.rspid) o.fmt_ok = 0;
        rbeat++;
        if (vif.mon_cb.rlast) begin o.nbeats = 5'(rbeat); rbeat = 0; void'(ar_q.pop_front()); publish(o); end
      end
    end
  end
  if (vif.mon_cb.wvalid && vif.mon_cb.wready) begin
    if (wq.size() == 0) `uvm_error("MON", "ACE-Lite W beat before its AW")
    else begin
      ace_lite_transaction o = wq[0];
      o.wdata[64 * wbeat +: 64] = vif.mon_cb.wdata; o.wstrb[8 * wbeat +: 8] = vif.mon_cb.wstrb;
      if (vif.mon_cb.wlast != (wbeat == o.len)) o.fmt_ok = 0;
      wbeat++;
      if (wbeat == o.len + 1) begin o.nbeats = 5'(wbeat); wbeat = 0; void'(wq.pop_front()); end
    end
  end
  // requests: AW before AR (the interconnect's acceptance order)
  if (vif.mon_cb.awvalid && vif.mon_cb.awready) begin
    ace_lite_transaction t = ace_lite_transaction::type_id::create("t");
    t.id = vif.mon_cb.awid; t.addr = vif.mon_cb.awaddr; t.len = vif.mon_cb.awlen; t.burst = vif.mon_cb.awburst;
    t.cache = vif.mon_cb.awcache; t.snoop = {1'b0, vif.mon_cb.awsnoop}; t.domain = vif.mon_cb.awdomain;
    t.bar1 = vif.mon_cb.awbar[1]; t.fmt_ok = 1;
    if (vif.mon_cb.awbar[0]) begin
      t.kind = ACE_BARRIER; t.nbeats = 1; t.nresp = 2;
      if (!(vif.mon_cb.arvalid && vif.mon_cb.arready && vif.mon_cb.arbar[0]))
        `uvm_error("MON", "ACE-Lite write barrier taken without its read barrier")
      else begin
        if (vif.mon_cb.arid != t.id || vif.mon_cb.ardomain != t.domain || vif.mon_cb.arbar != vif.mon_cb.awbar ||
            vif.mon_cb.arlen != 0 || vif.mon_cb.arsnoop != 0) t.fmt_ok = 0;
        ar_q.push_back(t);
      end
    end else begin
      t.kind = ACE_WRITE; wq.push_back(t);
    end
    aw_q.push_back(t);
  end
  if (vif.mon_cb.arvalid && vif.mon_cb.arready && !vif.mon_cb.arbar[0]) begin
    ace_lite_transaction t = ace_lite_transaction::type_id::create("t");
    t.kind = ACE_READ; t.id = vif.mon_cb.arid; t.addr = vif.mon_cb.araddr; t.len = vif.mon_cb.arlen;
    t.burst = vif.mon_cb.arburst; t.cache = vif.mon_cb.arcache; t.snoop = vif.mon_cb.arsnoop;
    t.domain = vif.mon_cb.ardomain; t.bar1 = vif.mon_cb.arbar[1]; t.fmt_ok = 1;
    ar_q.push_back(t);
  end else if (vif.mon_cb.arvalid && vif.mon_cb.arready && !(vif.mon_cb.awvalid && vif.mon_cb.awready && vif.mon_cb.awbar[0]))
    `uvm_error("MON", "ACE-Lite read barrier taken without its write barrier")
end
""",
    sb_members="""bit [63:0] mem [128], cdat [128];   // memory and the shareable copy of each line (reset 0)
bit cv [16], cd [16];""",
    predict="""
begin
  int unsigned op = t.opc();
  t.rdata = 0; t.fmt_ok = 1; t.rspid = t.id;
  if (t.kind == ACE_BARRIER) begin
    t.nbeats = 1;
    t.resp = {28'h0, 2'b00, (t.len == 0 && t.snoop == 0 && t.burst == 2'b01) ? 2'b00 : 2'b10};
  end else if (t.kind == ACE_WRITE) begin
    bit [1:0] r = 2'b00;
    t.nbeats = 5'(t.len + 1);
    for (int unsigned i = 0; i <= t.len; i++) begin
      bit [11:0] a = t.baddr(i);
      if (a[11:10] != 2'b00) r = 2'b11;
      else if (op == ACE_WNS) begin
        for (int b = 0; b < 8; b++) if (t.wstrb[8 * i + b]) mem[a[9:3]][8 * b +: 8] = t.wdata[64 * i + 8 * b +: 8];
      end else if (op == ACE_WU || op == ACE_WLU) begin
        if (!cv[a[9:6]]) for (int j = 0; j < 8; j++) cdat[{a[9:6], 3'(j)}] = mem[{a[9:6], 3'(j)}];
        cv[a[9:6]] = 1; cd[a[9:6]] = 1;
        for (int b = 0; b < 8; b++) if (t.wstrb[8 * i + b]) cdat[a[9:3]][8 * b +: 8] = t.wdata[64 * i + 8 * b +: 8];
      end
    end
    t.resp = {30'h0, (op == ACE_ERR) ? 2'b10 : r};
  end else begin
    bit cmo = (op == ACE_CS || op == ACE_CI || op == ACE_MI);
    t.nbeats = cmo ? 1 : 5'(t.len + 1);
    t.resp = 0;
    for (int unsigned i = 0; i < t.nbeats; i++) begin
      bit [11:0] a = t.baddr(i);
      if (op == ACE_ERR) t.resp[2 * i +: 2] = 2'b10;
      else if (a[11:10] != 2'b00) t.resp[2 * i +: 2] = 2'b11;
      else if (op == ACE_RNS) t.rdata[64 * i +: 64] = mem[a[9:3]];
      else if (op == ACE_RONCE) t.rdata[64 * i +: 64] = cv[a[9:6]] ? cdat[a[9:3]] : mem[a[9:3]];
    end
    if (cmo && t.baddr(0) < 12'h400) begin
      bit [3:0] l = t.baddr(0) >> 6;
      if (cd[l] && op != ACE_MI) for (int j = 0; j < 8; j++) mem[{l, 3'(j)}] = cdat[{l, 3'(j)}];
      cd[l] = 0;
      if (op != ACE_CS) cv[l] = 0;
    end
  end
end
""",
    chk_members="int unsigned n_rejected = 0;   // encodings the interconnect must reject (SLVERR predicted)",
    checks="""
if (t.opc() == ACE_ERR) n_rejected++;
if (t.addr[2:0] != 3'b000) fail(t, "address not 64-bit aligned");
if (t.kind == ACE_BARRIER && (t.len != 0 || t.snoop != 0 || t.burst != 2'b01))
  fail(t, "barrier with a length, a snoop type or a non-INCR burst");
if (t.kind != ACE_BARRIER && t.burst == 2'b01 && 13'(t.addr) + 13'(8 * t.len) > 13'hFF8)
  fail(t, "INCR burst crosses the 4 KB boundary");
if (t.opc() inside {ACE_CS, ACE_CI, ACE_MI, ACE_WLU} && (t.len != 7 || t.addr[5:0] != 0))
  fail(t, "cache maintenance / WriteLineUnique not one aligned 64-byte line");
if (t.opc() == ACE_WLU && t.wstrb[63:0] != '1) fail(t, "WriteLineUnique without every write strobe");
if ((t.domain == 2'b01 || t.domain == 2'b10) && !t.cache[1]) fail(t, "shareable transaction that is not modifiable");
if (!t.fmt_ok) fail(t, "RID changed in a burst, WLAST misplaced or barrier pair mismatch");
""",
    coverage="""
cp_op     : coverpoint tr.opc() { bins rns = {ACE_RNS}; bins ronce = {ACE_RONCE}; bins cs = {ACE_CS}; bins ci = {ACE_CI};
                                  bins mi = {ACE_MI}; bins wns = {ACE_WNS}; bins wu = {ACE_WU}; bins wlu = {ACE_WLU};
                                  bins bar = {ACE_BAR}; bins err = {ACE_ERR}; }
cp_rdom   : coverpoint tr.domain iff (tr.kind == ACE_READ && tr.snoop == 0) { bins nsh = {0}; bins ish = {1}; bins osh = {2}; bins sys = {3}; }
cp_wdom   : coverpoint tr.domain iff (tr.kind == ACE_WRITE && tr.snoop == 0) { bins nsh = {0}; bins ish = {1}; bins osh = {2}; bins sys = {3}; }
cp_len    : coverpoint tr.len iff (tr.kind != ACE_BARRIER) { bins one = {0}; bins mid = {[1:6]}; bins line = {7}; bins long_ = {[8:15]}; }
cp_burst  : coverpoint tr.burst iff (tr.kind != ACE_BARRIER) { bins incr = {1}; bins wrap = {2}; }
cp_rresp  : coverpoint tr.resp[1:0] iff (tr.kind == ACE_READ) { bins okay = {0}; bins slverr = {2}; bins decerr = {3}; }
cp_bresp  : coverpoint tr.resp[1:0] iff (tr.kind == ACE_WRITE) { bins okay = {0}; bins slverr = {2}; bins decerr = {3}; }
cp_bar    : coverpoint tr.bar1 iff (tr.kind == ACE_BARRIER) { bins memory = {0}; bins sync = {1}; }
cp_strb   : coverpoint tr.wstrb[7:0] iff (tr.kind == ACE_WRITE) { bins full = {8'hFF}; bins part = {[8'h01:8'hFE]}; }
""",
    directed="""
// write / read every operation on line 4 (0x100) in an order that makes the copy visible
t = item(); t.kind = ACE_WRITE; t.id = 1; t.addr = 12'h100; t.len = 7; t.burst = 1; t.cache = 4'b0010; t.domain = 0;
for (int i = 0; i < 8; i++) begin t.wdata[64 * i +: 64] = 64'h100 + i; t.wstrb[8 * i +: 8] = 8'hFF; end
send(t);
t = item(); t.kind = ACE_WRITE; t.id = 2; t.addr = 12'h108; t.len = 1; t.burst = 1; t.cache = 4'b1111; t.domain = 1;
t.wdata[63:0] = 64'h55; t.wdata[127:64] = 64'h66; t.wstrb[15:0] = 16'h0F0F; send(t);
rd(3, 12'h100, 7, 1, 4'b1111, 0, 1);       // ReadOnce: merged copy
rd(4, 12'h100, 7, 1, 4'b0010, 0, 0);       // ReadNoSnoop: memory
rd(5, 12'h100, 7, 1, 4'b1111, 8, 2);       // CleanShared
rd(6, 12'h100, 7, 1, 4'b0010, 0, 0);       // memory now updated
t = item(); t.kind = ACE_WRITE; t.id = 7; t.addr = 12'h110; t.len = 0; t.burst = 1; t.cache = 4'b1111; t.domain = 2;
t.wdata[63:0] = 64'h77; t.wstrb[7:0] = 8'hFF; send(t);
rd(8, 12'h100, 7, 1, 4'b1111, 13, 1);      // MakeInvalid drops the WriteUnique
rd(9, 12'h110, 0, 1, 4'b1111, 0, 1);
t = item(); t.kind = ACE_WRITE; t.id = 10; t.addr = 12'h140; t.len = 7; t.burst = 1; t.cache = 4'b1111; t.domain = 1; t.snoop = 1;
for (int i = 0; i < 8; i++) begin t.wdata[64 * i +: 64] = 64'hF00 + i; t.wstrb[8 * i +: 8] = 8'hFF; end
send(t);                                    // WriteLineUnique
rd(11, 12'h140, 7, 1, 4'b1111, 9, 0);      // CleanInvalid
rd(12, 12'h140, 7, 1, 4'b0010, 0, 0);
// WRAP bursts of every length
rd(13, 12'h108, 1, 2, 4'b0010, 0, 0); rd(14, 12'h118, 3, 2, 4'b0010, 0, 0);
rd(15, 12'h128, 7, 2, 4'b0010, 0, 0); rd(0, 12'h1F8, 15, 2, 4'b0010, 0, 0);
// rejected encodings, undecoded addresses, a burst running out of memory
rd(1, 12'h010, 1, 1, 4'b0010, 3, 0);       // reserved ARSNOOP
rd(2, 12'h010, 0, 1, 4'b1111, 0, 3);       // System domain with a cacheable AxCACHE: SLVERR
rd(3, 12'h010, 3, 2, 4'b0010, 0, 0);       // WRAP of 4 beats from an unaligned start is fine; 3 beats is not:
rd(4, 12'h010, 2, 2, 4'b0010, 0, 0);       // WRAP of 3 beats: SLVERR
rd(5, 12'h800, 3, 1, 4'b0010, 0, 0);
rd(6, 12'h3F0, 3, 1, 4'b0010, 0, 0);
t = item(); t.kind = ACE_WRITE; t.id = 7; t.addr = 12'h3F8; t.len = 1; t.burst = 1; t.cache = 4'b0010; t.domain = 3;
t.wdata[127:0] = '1; t.wstrb[15:0] = 16'hFFFF; send(t);
// both barrier types, then back-to-back reads that fill the queue
t = item(); t.kind = ACE_BARRIER; t.id = 8; t.burst = 1; t.domain = 1; t.cache = 4'b0010; send(t);
t = item(); t.kind = ACE_BARRIER; t.id = 9; t.burst = 1; t.domain = 3; t.cache = 4'b0010; t.bar1 = 1; send(t);
for (int i = 0; i < 8; i++) rd(i, 12'h100 + 12'(8 * i), 0, 1, 4'b0010, 0, 0);
""",
    seq_tasks="""
// read: id, address, ARLEN, burst, ARCACHE, ARSNOOP, ARDOMAIN
task rd(int id, bit [11:0] a, int len, bit [1:0] bt, bit [3:0] c, int sn, bit [1:0] dom);
  ace_lite_transaction r = ace_lite_transaction::type_id::create("req");
  r.kind = ACE_READ; r.id = id; r.addr = a; r.len = len; r.burst = bt; r.cache = c; r.snoop = sn; r.domain = dom;
  start_item(r);
  finish_item(r);
endtask""",
    drain_ns=4000,
    model=MODEL,
    sva=SVA,
    smoke=SMOKE,
)
