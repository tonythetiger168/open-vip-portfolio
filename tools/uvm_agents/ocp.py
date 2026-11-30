# OCP (Open Core Protocol 3.0) master on a 32-bit single-threaded port with
# one request per burst beat (MBurstSingleReq = 0):
#   MCmd  IDLE 0, WR 1, RD 2, RDEX 3, RDL 4, WRNP 5, WRC 6, BCST 7
#   MAddr / MData / MByteEn, MBurstLength (1-16), MBurstSeq (INCR 0, WRAP 2,
#   STRM 5 supported), MReqLast on the last beat; SCmdAccept accepts a beat
#   SResp NULL 0, DVA 1, FAIL 2, ERR 3 with SData / SRespLast, held until
#   MRespAccept. WR and BCST are posted (no response); every RD, RDEX, RDL,
#   WRNP and WRC beat gets one response, in order.
#
# tb/top_tb.sv ocp_model (slave): 256 x 32-bit memory at 0x000-0x3FC, reset 0
# (words 0..15 are the UVM RAL registers). Byte enables on writes. Responses
# queue up (3 deep, 0-2 clocks each); SCmdAccept drops while the queue is full
# (an LFSR adds wait states). A beat gets ERR and has no effect when:
#   * its address is misaligned or above 0x3FC
#   * MBurstLength 0, MBurstSeq not INCR / WRAP / STRM, WRAP with a length that
#     is not a power of two, RDEX / RDL / WRC with length != 1 (every beat)
#   * later beats: MCmd, MBurstLength or MBurstSeq changed, or the address is
#     not the next one of the sequence (WRAP wraps at length * 4 bytes)
#   * MReqLast not exactly on the last beat
#   * after RDEX the next request is not a single WR / WRNP to the same
#     address (the lock is released either way)
# RDL sets a reservation on its address; WRC writes and answers DVA only if
# the reservation is still there, else FAIL; any write to the reserved word
# and every WRC clear it.

DEFS = """
localparam bit [2:0] OCP_IDLE = 3'd0, OCP_WR = 3'd1, OCP_RD = 3'd2, OCP_RDEX = 3'd3, OCP_RDL = 3'd4,
                     OCP_WRNP = 3'd5, OCP_WRC = 3'd6, OCP_BCST = 3'd7;
localparam bit [1:0] OCP_NULL = 2'd0, OCP_DVA = 2'd1, OCP_FAIL = 2'd2, OCP_SERR = 2'd3;
localparam bit [2:0] OCP_INCR = 3'd0, OCP_WRAP = 3'd2, OCP_XOR = 3'd4, OCP_STRM = 3'd5;
// injected faults
localparam bit [1:0] OCP_INJ_NONE = 2'd0, OCP_INJ_ADDR = 2'd1, OCP_INJ_LAST = 2'd2, OCP_INJ_CMD = 2'd3;

function automatic bit ocp_posted(bit [2:0] c);
  return c == OCP_WR || c == OCP_BCST;
endfunction
function automatic bit ocp_write(bit [2:0] c);
  return c == OCP_WR || c == OCP_BCST || c == OCP_WRNP || c == OCP_WRC;
endfunction
// address of beat k of a burst (unsupported sequences as INCR)
function automatic bit [31:0] ocp_baddr(bit [31:0] base, int unsigned k, bit [4:0] len, bit [2:0] seq);
  if (seq == OCP_STRM) return base;
  if (seq == OCP_WRAP && len != 0) begin
    bit [31:0] blk = {25'h0, len, 2'b00};
    bit [31:0] lo = base & ~(blk - 1);
    return lo + ((base - lo + 4 * k) & (blk - 1));
  end
  return base + 4 * k;
endfunction
function automatic bit [31:0] ocp_merge(bit [31:0] old, bit [31:0] d, bit [3:0] be);
  for (int i = 0; i < 4; i++) if (be[i]) old[8 * i +: 8] = d[8 * i +: 8];
  return old;
endfunction
function automatic bit [31:0] ocp_xs(bit [31:0] x);
  x ^= x << 13; x ^= x >> 17; x ^= x << 5;
  return x;
endfunction
"""

MODEL = """
module ocp_model (
  input  logic        clk,
  input  logic        rst_n,
  input  logic [2:0]  mcmd,
  input  logic [31:0] maddr,
  input  logic [31:0] mdata,
  input  logic [3:0]  mbyteen,
  input  logic [4:0]  mburstlength,
  input  logic [2:0]  mburstseq,
  input  logic        mreqlast,
  input  logic        mrespaccept,
  output logic        scmdaccept,
  output logic [1:0]  sresp,
  output logic [31:0] sdata,
  output logic        sresplast
);
  logic [31:0] mem [0:255];
  logic [34:0] q_e [0:2];      // {resp, last, data}
  logic [1:0]  q_t [0:2];      // clocks before the entry may be presented
  logic [1:0]  qn, n;
  logic [4:0]  bk, b_len, nl;
  logic [2:0]  b_cmd, b_seq;
  logic [31:0] b_base, ea, rd, blk, lo;
  logic        lock, resv, e, wr_ok, first;
  logic [31:0] lock_a, resv_a;
  logic [7:0]  lfsr;
  logic [1:0]  rs;
  logic [34:0] t_e [0:2];
  logic [1:0]  t_t [0:2];

  assign scmdaccept = rst_n && qn != 2'd3 && lfsr[2:0] != 3'b000;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < 256; i++) mem[i] <= 32'h0;
      for (int i = 0; i < 3; i++) begin q_e[i] <= 35'h0; q_t[i] <= 2'd0; end
      qn <= 2'd0; bk <= 5'd0; b_len <= 5'd0; b_cmd <= 3'd0; b_seq <= 3'd0; b_base <= 32'h0;
      lock <= 1'b0; resv <= 1'b0; lock_a <= 32'h0; resv_a <= 32'h0; lfsr <= 8'h9D;
      sresp <= 2'd0; sdata <= 32'h0; sresplast <= 1'b0;
    end else begin
      lfsr <= {lfsr[6:0], lfsr[7] ^ lfsr[5] ^ lfsr[4] ^ lfsr[3]};
      for (int i = 0; i < 3; i++) begin t_e[i] = q_e[i]; t_t[i] = (q_t[i] != 2'd0) ? q_t[i] - 2'd1 : 2'd0; end
      n = qn;
      // ---- response port: hold until MRespAccept, then the next ready entry
      if (sresp == 2'd0 || mrespaccept) begin
        if (n != 2'd0 && q_t[0] == 2'd0) begin
          {sresp, sresplast, sdata} <= t_e[0];
          t_e[0] = t_e[1]; t_t[0] = t_t[1]; t_e[1] = t_e[2]; t_t[1] = t_t[2];
          n = n - 2'd1;
        end else begin
          sresp <= 2'd0; sresplast <= 1'b0; sdata <= 32'h0;
        end
      end
      // ---- request beat
      if (mcmd != 3'd0 && scmdaccept) begin
        first = (bk == 5'd0);
        nl = first ? mburstlength : b_len;
        if (nl == 5'd0) nl = 5'd1;
        e = (maddr[1:0] != 2'b00) || (maddr[31:10] != 22'h0);
        if (mburstlength == 5'd0) e = 1'b1;
        if (!(mburstseq == 3'd0 || mburstseq == 3'd2 || mburstseq == 3'd5)) e = 1'b1;
        if (mburstseq == 3'd2 && (mburstlength & (mburstlength - 5'd1)) != 5'd0) e = 1'b1;
        if ((mcmd == 3'd3 || mcmd == 3'd4 || mcmd == 3'd6) && mburstlength != 5'd1) e = 1'b1;
        if (first) begin
          if (lock && !((mcmd == 3'd1 || mcmd == 3'd5) && maddr == lock_a && mburstlength == 5'd1)) e = 1'b1;
          lock <= 1'b0;
          b_cmd <= mcmd; b_len <= mburstlength; b_seq <= mburstseq; b_base <= maddr;
        end else begin
          if (b_seq == 3'd5) ea = b_base;
          else if (b_seq == 3'd2) begin
            blk = {25'h0, b_len, 2'b00}; lo = b_base & ~(blk - 32'd1);
            ea = lo + ((b_base - lo + {25'h0, bk, 2'b00}) & (blk - 32'd1));
          end else ea = b_base + {25'h0, bk, 2'b00};
          if (mcmd != b_cmd || mburstlength != b_len || mburstseq != b_seq || maddr != ea) e = 1'b1;
        end
        if (mreqlast != (bk == nl - 5'd1)) e = 1'b1;
        bk <= (bk == nl - 5'd1) ? 5'd0 : bk + 5'd1;
        // ---- effect
        rd = 32'h0; rs = e ? 2'd3 : 2'd1; wr_ok = 1'b0;
        if (!e) begin
          case (mcmd)
            3'd1, 3'd5, 3'd7: wr_ok = 1'b1;
            3'd2: rd = mem[maddr[9:2]];
            3'd3: begin rd = mem[maddr[9:2]]; lock <= 1'b1; lock_a <= maddr; end
            3'd4: begin rd = mem[maddr[9:2]]; resv <= 1'b1; resv_a <= maddr; end
            3'd6: begin
              if (resv && resv_a == maddr) wr_ok = 1'b1;
              else rs = 2'd2;
              resv <= 1'b0;
            end
            default: ;
          endcase
          if (wr_ok) begin
            for (int b = 0; b < 4; b++) if (mbyteen[b]) mem[maddr[9:2]][8 * b +: 8] <= mdata[8 * b +: 8];
            if (resv && resv_a == maddr) resv <= 1'b0;
          end
        end
        if (!(mcmd == 3'd1 || mcmd == 3'd7)) begin
          t_e[n] = {rs, bk == nl - 5'd1, rd}; t_t[n] = {1'b0, lfsr[3]} + {1'b0, lfsr[6] & lfsr[1]};
          n = n + 2'd1;
        end
      end
      for (int i = 0; i < 3; i++) begin q_e[i] <= t_e[i]; q_t[i] <= t_t[i]; end
      qn <= n;
    end
  end
endmodule
"""

SVA = """
assert property (@(posedge clk) disable iff (!rst_n) !$isunknown({mcmd, mrespaccept}))
  else $error("OCP: X on MCmd / MRespAccept");
assert property (@(posedge clk) disable iff (!rst_n) mcmd != 3'd0 |-> !$isunknown({maddr, mdata, mbyteen, mburstlength, mburstseq, mreqlast}))
  else $error("OCP: X on the request with MCmd active");
assert property (@(posedge clk) disable iff (!rst_n) !$isunknown({scmdaccept, sresp}))
  else $error("OCP: X on SCmdAccept / SResp");
assert property (@(posedge clk) disable iff (!rst_n) sresp != 2'd0 |-> !$isunknown({sdata, sresplast}))
  else $error("OCP: X on SData / SRespLast with a response");
// master: request held until SCmdAccept
assert property (@(posedge clk) disable iff (!rst_n)
                 mcmd != 3'd0 && !scmdaccept |=> $stable({mcmd, maddr, mdata, mbyteen, mburstlength, mburstseq, mreqlast}))
  else $error("OCP: request changed before SCmdAccept");
// slave: response held until MRespAccept
assert property (@(posedge clk) disable iff (!rst_n) sresp != 2'd0 && !mrespaccept |=> $stable({sresp, sdata, sresplast}))
  else $error("OCP: response changed before MRespAccept");
assert property (@(posedge clk) disable iff (!rst_n) sresp != 2'd1 && sresp != 2'd0 |-> sdata == 32'h0)
  else $error("OCP: data on a FAIL / ERR response");
cover property (@(posedge clk) disable iff (!rst_n) mcmd != 3'd0 && !scmdaccept ##1 scmdaccept);
cover property (@(posedge clk) disable iff (!rst_n) sresp == 2'd2);
cover property (@(posedge clk) disable iff (!rst_n) sresp == 2'd3);
cover property (@(posedge clk) disable iff (!rst_n) mcmd == 3'd2 && mburstseq == 3'd2 && mburstlength == 5'd4 && scmdaccept);
cover property (@(posedge clk) disable iff (!rst_n) sresp != 2'd0 && !mrespaccept);
"""

SMOKE = """
int checks = 0;
int fails  = 0;

logic clk = 1'b0;
logic rst_n = 1'b0;
logic [2:0]  mcmd = 0, mburstseq = 0;
logic [31:0] maddr = 0, mdata = 0;
logic [3:0]  mbyteen = 0;
logic [4:0]  mburstlength = 1;
logic        mreqlast = 0, mrespaccept = 1;
wire         scmdaccept, sresplast;
wire  [1:0]  sresp;
wire  [31:0] sdata;

always #5 clk = ~clk;

ocp_model u_dut (.clk(clk), .rst_n(rst_n), .mcmd(mcmd), .maddr(maddr), .mdata(mdata), .mbyteen(mbyteen),
                 .mburstlength(mburstlength), .mburstseq(mburstseq), .mreqlast(mreqlast), .mrespaccept(mrespaccept),
                 .scmdaccept(scmdaccept), .sresp(sresp), .sdata(sdata), .sresplast(sresplast));

task automatic chk(input bit ok, input string msg);
  checks++;
  if (!ok) begin fails++; $display("  [FAIL] %s", msg); end
endtask

// response log, filled at every posedge
logic [1:0]  r_rs [0:1023];
logic [31:0] r_d  [0:1023];
logic        r_l  [0:1023];
int nr = 0, nwait = 0, nhold = 0, hold_bad = 0;
logic [34:0] rp = 0;
logic rv_p = 0, ra_p = 1;
always @(posedge clk) begin
  if (sresp != 2'd0 && mrespaccept) begin r_rs[nr % 1024] = sresp; r_d[nr % 1024] = sdata; r_l[nr % 1024] = sresplast; nr++; end
  if (mcmd != 3'd0 && !scmdaccept) nwait++;
  if (rv_p && !ra_p) begin nhold++; if ({sresp, sresplast, sdata} !== rp) hold_bad++; end
  rv_p = (sresp != 2'd0); ra_p = mrespaccept; rp = {sresp, sresplast, sdata};
end

task automatic idle(input int n); repeat (n) @(negedge clk); endtask
// one request beat
task automatic beat(input logic [2:0] c, input logic [31:0] a, input logic [31:0] d, input logic [3:0] be,
                    input logic [4:0] len, input logic [2:0] seq, input bit last);
  bit acc;
  mcmd = c; maddr = a; mdata = d; mbyteen = be; mburstlength = len; mburstseq = seq; mreqlast = last;
  do begin @(posedge clk); acc = scmdaccept; @(negedge clk); end while (!acc);
  mcmd = 0; mreqlast = 0;
endtask
// a whole burst: len beats on the sequence's addresses
task automatic burst(input logic [2:0] c, input logic [31:0] a, input logic [31:0] d0, input logic [4:0] len,
                     input logic [2:0] seq);
  int n = (len == 0) ? 1 : len;
  for (int k = 0; k < n; k++) begin
    logic [31:0] ad;
    if (seq == 3'd5) ad = a;
    else if (seq == 3'd2) ad = (a & ~((len * 4) - 1)) + ((a - (a & ~((len * 4) - 1)) + 4 * k) & ((len * 4) - 1));
    else ad = a + 4 * k;
    beat(c, ad, d0 + k, 4'hF, len, seq, k == n - 1);
  end
endtask
int r0;
task automatic wr_(input int n);
  int to = 0;
  while (nr < r0 + n && to < 200) begin @(negedge clk); to++; end
endtask
function automatic bit rsp(input int k, input logic [1:0] rs, input logic [31:0] d, input bit l);
  rsp = r_rs[(r0 + k) % 1024] == rs && r_d[(r0 + k) % 1024] == d && r_l[(r0 + k) % 1024] == l;
endfunction
task automatic rd1(input logic [31:0] a); beat(3'd2, a, 0, 4'hF, 5'd1, 3'd0, 1); endtask

initial begin
  idle(3);
  chk(!scmdaccept && sresp == 0, "idle in reset");
  @(negedge clk); rst_n = 1; idle(2);
  // ---- reset value 0, WRNP / WR / BCST, byte enables
  r0 = nr;
  rd1(32'h3C);
  beat(3'd5, 32'h00, 32'h1111_2222, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd1, 32'h04, 32'hAAAA_BBBB, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd7, 32'h08, 32'hCCCC_DDDD, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd1, 32'h04, 32'h1234_5678, 4'b0101, 5'd1, 3'd0, 1);
  rd1(32'h00); rd1(32'h04); rd1(32'h08);
  wr_(5);
  chk(nr == r0 + 5, $sformatf("posted WR / BCST have no response (%0d)", nr - r0));
  chk(rsp(0, 2'd1, 32'h0, 1), "reset value 0");
  chk(rsp(1, 2'd1, 32'h0, 1), "WRNP: DVA with no data");
  chk(rsp(2, 2'd1, 32'h1111_2222, 1) && rsp(3, 2'd1, 32'hAA34_BB78, 1) && rsp(4, 2'd1, 32'hCCCC_DDDD, 1),
      "WRNP / WR / BCST data, byte enables 0101");
  // ---- INCR, WRAP, STRM bursts
  r0 = nr;
  burst(3'd5, 32'h100, 32'hB000_0000, 5'd4, 3'd0);
  burst(3'd2, 32'h100, 0, 5'd4, 3'd0);
  wr_(8);
  chk(rsp(3, 2'd1, 0, 1) && !r_l[(r0 + 2) % 1024], "WRNP burst: one response per beat, SRespLast on the last");
  chk(rsp(4, 2'd1, 32'hB000_0000, 0) && rsp(5, 2'd1, 32'hB000_0001, 0) && rsp(6, 2'd1, 32'hB000_0002, 0) &&
      rsp(7, 2'd1, 32'hB000_0003, 1), "INCR read burst");
  r0 = nr;
  burst(3'd2, 32'h108, 0, 5'd4, 3'd2);             // 0x108 0x10C 0x100 0x104
  burst(3'd1, 32'h204, 32'hC000_0000, 5'd2, 3'd2); // 0x204 0x200
  burst(3'd2, 32'h200, 0, 5'd2, 3'd0);
  burst(3'd5, 32'h300, 32'hD000_0000, 5'd3, 3'd5); // the same word three times
  burst(3'd2, 32'h300, 0, 5'd3, 3'd5);
  wr_(12);
  chk(rsp(0, 2'd1, 32'hB000_0002, 0) && rsp(1, 2'd1, 32'hB000_0003, 0) && rsp(2, 2'd1, 32'hB000_0000, 0) &&
      rsp(3, 2'd1, 32'hB000_0001, 1), "WRAP 4 from 0x108 wraps at 0x110");
  chk(rsp(4, 2'd1, 32'hC000_0001, 0) && rsp(5, 2'd1, 32'hC000_0000, 1), "WRAP 2 write from 0x204");
  chk(rsp(9, 2'd1, 32'hD000_0002, 0) && rsp(10, 2'd1, 32'hD000_0002, 0) && rsp(11, 2'd1, 32'hD000_0002, 1),
      "STRM: one address, last write wins");
  r0 = nr;
  burst(3'd5, 32'h380, 32'hE000_0000, 5'd16, 3'd0);
  burst(3'd2, 32'h380, 0, 5'd16, 3'd0);
  wr_(32);
  begin
    bit ok;
    ok = 1;
    for (int k = 0; k < 16; k++) if (!rsp(16 + k, 2'd1, 32'hE000_0000 + k, k == 15)) ok = 0;
    chk(ok, "16-beat bursts");
  end

  // ---- ERR: address, burst shape
  r0 = nr;
  rd1(32'h02);                                        // misaligned
  rd1(32'h400);                                       // above the memory
  beat(3'd5, 32'h3FC, 32'h5, 4'hF, 5'd2, 3'd0, 0);    // burst running off the end
  beat(3'd5, 32'h400, 32'h6, 4'hF, 5'd2, 3'd0, 1);
  beat(3'd2, 32'h10, 0, 4'hF, 5'd0, 3'd0, 1);         // length 0
  beat(3'd2, 32'h10, 0, 4'hF, 5'd1, 3'd4, 1);         // XOR: unsupported
  burst(3'd2, 32'h10, 0, 5'd3, 3'd2);                 // WRAP 3
  wr_(9);
  chk(rsp(0, 2'd3, 0, 1) && rsp(1, 2'd3, 0, 1), "misaligned / out of range: ERR");
  chk(rsp(2, 2'd1, 0, 0) && rsp(3, 2'd3, 0, 1), "burst off the end: ERR on the beat outside");
  chk(rsp(4, 2'd3, 0, 1) && rsp(5, 2'd3, 0, 1), "length 0, XOR: ERR");
  chk(rsp(6, 2'd3, 0, 0) && rsp(7, 2'd3, 0, 0) && rsp(8, 2'd3, 0, 1), "WRAP 3: ERR on every beat");
  r0 = nr;
  rd1(32'h3FC);
  wr_(1);
  chk(rsp(0, 2'd1, 32'h5, 1), "only the beat inside was written");
  r0 = nr;
  beat(3'd5, 32'h40, 32'h41, 4'hF, 5'd3, 3'd0, 0);
  beat(3'd5, 32'h48, 32'h42, 4'hF, 5'd3, 3'd0, 0);    // address skips a word
  beat(3'd5, 32'h48, 32'h43, 4'hF, 5'd3, 3'd0, 1);
  beat(3'd2, 32'h50, 0, 4'hF, 5'd2, 3'd0, 0);
  beat(3'd5, 32'h54, 32'h44, 4'hF, 5'd2, 3'd0, 1);    // command changed
  beat(3'd2, 32'h60, 0, 4'hF, 5'd2, 3'd0, 0);
  beat(3'd2, 32'h64, 0, 4'hF, 5'd4, 3'd0, 1);         // length changed
  beat(3'd2, 32'h70, 0, 4'hF, 5'd2, 3'd0, 1);         // MReqLast too early
  beat(3'd2, 32'h74, 0, 4'hF, 5'd2, 3'd0, 1);
  beat(3'd2, 32'h78, 0, 4'hF, 5'd2, 3'd0, 0);
  beat(3'd2, 32'h7C, 0, 4'hF, 5'd2, 3'd0, 0);         // MReqLast missing
  rd1(32'h44); rd1(32'h48);
  wr_(13);
  chk(rsp(0, 2'd1, 0, 0) && rsp(1, 2'd3, 0, 0) && rsp(2, 2'd1, 0, 1), "wrong address: ERR on that beat only");
  chk(rsp(3, 2'd1, 0, 0) && rsp(4, 2'd3, 0, 1), "MCmd changed in a burst: ERR");
  chk(rsp(5, 2'd1, 0, 0) && rsp(6, 2'd3, 0, 1), "MBurstLength changed: ERR");
  chk(rsp(7, 2'd3, 0, 0) && rsp(8, 2'd1, 0, 1) && rsp(9, 2'd1, 0, 0) && rsp(10, 2'd3, 0, 1), "MReqLast early / missing: ERR");
  chk(rsp(11, 2'd1, 0, 1) && rsp(12, 2'd1, 32'h43, 1), "ERR beats wrote nothing; the next beat on 0x48 did");

  // ---- RDEX: the next request must be a single write to the same word
  r0 = nr;
  beat(3'd3, 32'h80, 0, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd1, 32'h80, 32'h8080, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd3, 32'h80, 0, 4'hF, 5'd1, 3'd0, 1);
  rd1(32'h80);                                         // not a write: ERR, lock released
  rd1(32'h80);
  beat(3'd3, 32'h84, 0, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd5, 32'h88, 32'h8888, 4'hF, 5'd1, 3'd0, 1);  // other word: ERR
  beat(3'd3, 32'h84, 0, 4'hF, 5'd2, 3'd0, 0);         // RDEX burst: ERR
  beat(3'd3, 32'h88, 0, 4'hF, 5'd2, 3'd0, 1);
  wr_(8);
  chk(rsp(0, 2'd1, 0, 1) && rsp(1, 2'd1, 32'h8080, 1) && rsp(2, 2'd3, 0, 1) && rsp(3, 2'd1, 32'h8080, 1),
      "RDEX then WR to the word; RDEX then RD: ERR, then unlocked");
  chk(rsp(5, 2'd3, 0, 1) && rsp(6, 2'd3, 0, 0) && rsp(7, 2'd3, 0, 1), "RDEX then a write elsewhere / RDEX burst: ERR");
  r0 = nr; rd1(32'h88); wr_(1);
  chk(rsp(0, 2'd1, 0, 1), "the write after RDEX to another word did not happen");
  // ---- RDL / WRC reservation
  r0 = nr;
  beat(3'd4, 32'hC0, 0, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd6, 32'hC0, 32'hC0C0, 4'hF, 5'd1, 3'd0, 1);  // DVA
  beat(3'd6, 32'hC0, 32'hC1C1, 4'hF, 5'd1, 3'd0, 1);  // reservation gone: FAIL
  beat(3'd4, 32'hC0, 0, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd1, 32'hC0, 32'hC2C2, 4'h1, 5'd1, 3'd0, 1);  // write to the word clears it
  beat(3'd6, 32'hC0, 32'hC3C3, 4'hF, 5'd1, 3'd0, 1);  // FAIL
  beat(3'd4, 32'hC4, 0, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd1, 32'hC8, 32'h1, 4'hF, 5'd1, 3'd0, 1);     // other word: reservation kept
  beat(3'd6, 32'hC4, 32'hC5C5, 4'hF, 5'd1, 3'd0, 1);  // DVA
  beat(3'd4, 32'hC4, 0, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd6, 32'hC0, 32'hC4C4, 4'hF, 5'd1, 3'd0, 1);  // other address: FAIL, clears
  beat(3'd6, 32'hC4, 32'hC6C6, 4'hF, 5'd1, 3'd0, 1);  // FAIL
  beat(3'd4, 32'hC4, 0, 4'hF, 5'd2, 3'd0, 0);         // RDL burst: ERR
  beat(3'd4, 32'hC8, 0, 4'hF, 5'd2, 3'd0, 1);
  beat(3'd4, 32'hCC, 0, 4'hF, 5'd1, 3'd0, 1);
  beat(3'd6, 32'hCC, 32'hCCCC, 4'hF, 5'd1, 3'd0, 1);  // DVA
  rd1(32'hC0); rd1(32'hC4); rd1(32'hCC);
  wr_(17);
  chk(rsp(0, 2'd1, 0, 1) && rsp(1, 2'd1, 0, 1) && rsp(2, 2'd2, 0, 1), "RDL + WRC: DVA, a second WRC: FAIL");
  chk(rsp(3, 2'd1, 32'hC0C0, 1) && rsp(4, 2'd2, 0, 1), "write to the reserved word clears the reservation");
  chk(rsp(5, 2'd1, 0, 1) && rsp(6, 2'd1, 0, 1) && rsp(7, 2'd1, 32'hC5C5, 1), "write to another word keeps the reservation");
  chk(rsp(8, 2'd2, 0, 1) && rsp(9, 2'd2, 0, 1), "WRC elsewhere: FAIL and cleared");
  chk(rsp(10, 2'd3, 0, 0) && rsp(11, 2'd3, 0, 1) && rsp(12, 2'd1, 0, 1) && rsp(13, 2'd1, 0, 1), "RDL burst ERR; RDL + WRC DVA");
  chk(rsp(14, 2'd1, 32'hC0C2, 1) && rsp(15, 2'd1, 32'hC5C5, 1) && rsp(16, 2'd1, 32'hCCCC, 1), "only the successful WRCs wrote");

  // ---- response back-pressure and a full queue
  r0 = nr;
  mrespaccept = 0;
  for (int k = 0; k < 4; k++) rd1(32'h100 + 4 * k);
  mcmd = 3'd2; maddr = 32'h110; mbyteen = 4'hF; mburstlength = 1; mburstseq = 0; mreqlast = 1;
  idle(6);
  chk(!scmdaccept && nr == r0, "queue full: SCmdAccept low, responses held");
  mrespaccept = 1;
  while (!scmdaccept) @(negedge clk);
  @(negedge clk); mcmd = 0;
  wr_(5);
  chk(rsp(0, 2'd1, 32'hB000_0000, 1) && rsp(3, 2'd1, 32'hB000_0003, 1) && rsp(4, 2'd1, 0, 1) && hold_bad == 0 && nhold >= 6,
      $sformatf("held responses stable (%0d clocks)", nhold));
  r0 = nr;
  fork
    begin for (int i = 0; i < 40; i++) begin @(negedge clk); mrespaccept = (i % 3 != 1); end mrespaccept = 1; end
    burst(3'd2, 32'h380, 0, 5'd16, 3'd0);
  join
  wr_(16);
  begin
    bit ok;
    ok = 1;
    for (int k = 0; k < 16; k++) if (!rsp(k, 2'd1, 32'hE000_0000 + k, k == 15)) ok = 0;
    chk(ok && hold_bad == 0, "16 responses in order under MRespAccept back-pressure");
  end
  chk(nwait == 44, $sformatf("golden: SCmdAccept wait states %0d", nwait));

  // ---- reset clears memory and the reservation
  beat(3'd4, 32'hD0, 0, 4'hF, 5'd1, 3'd0, 1);
  idle(4);
  @(negedge clk); rst_n = 0; idle(2);
  chk(sresp == 0 && !scmdaccept, "reset");
  rst_n = 1; idle(2);
  r0 = nr;
  beat(3'd6, 32'h00, 32'h1, 4'hF, 5'd1, 3'd0, 1);   // reset: no reservation (address 0) and no lock
  rd1(32'h00);
  wr_(2);
  chk(rsp(0, 2'd2, 0, 1) && rsp(1, 2'd1, 0, 1), "after reset: no reservation, memory 0");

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
    vip="OCP-VIP", p="ocp", P="OCP", dir="ocp", family="Interconnect",
    desc="OCP 3.0 master VIP: WR / RD / RDEX / RDL / WRNP / WRC / BCST, INCR / WRAP / STRM bursts with MReqLast "
         "and SRespLast, byte enables, SCmdAccept / MRespAccept flow control, burst and lock error checks, UVM RAL.",
    about="""
The DUT model is an OCP slave with a 1 KB memory (reset 0; words 0..15 are the
UVM RAL registers). It takes one request per burst beat, supports INCR, WRAP
and STRM bursts of 1-16 beats, answers every non-posted beat in order (DVA /
FAIL / ERR with SRespLast) and holds a response until MRespAccept; SCmdAccept
drops while its response queue is full. Beats with a bad address, an
unsupported or changed burst shape, a misplaced MReqLast, or a request after
RDEX that is not a single write to the locked word get ERR and have no effect.
RDL / WRC implement a reservation: WRC writes only if no write to the word and
no other WRC came in between, and answers FAIL otherwise.

The driver sends each burst beat by beat with a random MRespAccept and can
inject a wrong beat address, a misplaced MReqLast or a changed MCmd. The
monitor rebuilds bursts by MBurstLength and pairs the responses in order; the
scoreboard's memory model predicts every response and read word. The UVM
register model (16 RW registers at 0x00-0x3C) runs reset, bit-bash and
write / mirror / read tests through the same agent (ocp_ral_test).""",
    timeout=400,
    ports=[
        ("in", "logic [2:0]", "mcmd"), ("in", "logic [31:0]", "maddr"), ("in", "logic [31:0]", "mdata"),
        ("in", "logic [3:0]", "mbyteen"), ("in", "logic [4:0]", "mburstlength"), ("in", "logic [2:0]", "mburstseq"),
        ("in", "logic", "mreqlast"), ("in", "logic", "mrespaccept"),
        ("out", "logic", "scmdaccept"), ("out", "logic [1:0]", "sresp"), ("out", "logic [31:0]", "sdata"),
        ("out", "logic", "sresplast"),
    ],
    defs=DEFS,
    cfg="""int unsigned respaccept_pct = 80;   // probability of MRespAccept each clock""",
    fields=[
        ("bit [2:0]", "cmd", "req", "norand"),
        ("bit [31:0]", "addr", "req", "norand"),
        ("bit [4:0]", "len", "req", "norand"),
        ("bit [2:0]", "seq", "req", "norand"),
        ("bit [2:0]", "mcmd", "req", "q"),          # per beat as driven
        ("bit [31:0]", "maddr", "req", "q"),
        ("bit", "mlast", "req", "q"),
        ("bit [31:0]", "wdata", "req", "q"),
        ("bit [3:0]", "byteen", "req", "q"),
        ("bit [1:0]", "resp", "rsp", "q"),          # per non-posted beat
        ("bit [31:0]", "rdata", "rsp", "q"),
        ("bit", "rlast_ok", "rsp"),                 # SRespLast on the last response only
        ("bit [31:0]", "seed", "info", "rand"),
        ("bit [1:0]", "inj", "info"),
        ("bit [2:0]", "gap", "info"),
        ("int unsigned", "need", "info"),           # monitor: responses still expected
    ],
    constraints="""
constraint c_seed { seed != 0; }
""",
    tr_functions="""
function int unsigned nbeats(); return (len == 0) ? 1 : len; endfunction
function bit [1:0] resp0(); return (resp.size() != 0) ? resp[0] : OCP_NULL; endfunction
function bit mcmd_changed(); foreach (mcmd[k]) if (mcmd[k] != cmd) return 1; return 0; endfunction

// per-beat queues from cmd / addr / len / seq / inj / seed
function void build();
  bit [31:0] x = seed | 32'h1;
  int unsigned n = nbeats();
  mcmd.delete(); maddr.delete(); mlast.delete(); wdata.delete(); byteen.delete();
  for (int unsigned k = 0; k < n; k++) begin
    x = ocp_xs(x);
    mcmd.push_back(cmd); maddr.push_back(ocp_baddr(addr, k, len, seq)); mlast.push_back(k == n - 1);
    wdata.push_back(ocp_write(cmd) ? x : 32'h0);
    byteen.push_back(ocp_write(cmd) && x[31:28] != 0 ? x[31:28] : 4'hF);
  end
  if (inj == OCP_INJ_ADDR && n > 1) maddr[1] = maddr[1] + 32'h10;
  if (inj == OCP_INJ_LAST) begin mlast[n - 1] = 0; if (n > 1) mlast[0] = 1; end
  if (inj == OCP_INJ_CMD && n > 1 && (cmd == OCP_RD || cmd == OCP_WRNP)) begin
    mcmd[n - 1] = (cmd == OCP_RD) ? OCP_WRNP : OCP_RD;
    wdata[n - 1] = (cmd == OCP_RD) ? x ^ 32'h5A5A_5A5A : 32'h0; byteen[n - 1] = 4'hF;
  end
  need = 0;
  foreach (mcmd[k]) if (!ocp_posted(mcmd[k])) need++;
endfunction

// the item is built from seed (Verilator can return solutions that break constraints)
function void post_randomize();
  bit [31:0] x = ocp_xs(seed | 32'h1);
  int unsigned r = x % 100;
  cmd = (r < 18) ? OCP_WR : (r < 46) ? OCP_RD : (r < 66) ? OCP_WRNP : (r < 72) ? OCP_RDEX :
        (r < 80) ? OCP_RDL : (r < 90) ? OCP_WRC : OCP_BCST;
  x = ocp_xs(x); r = x % 100;
  len = (r < 2) ? 5'd0 : (r < 50) ? 5'd1 : (r < 85) ? 5'(2 + x[10:8]) : (r < 95) ? 5'd4 : 5'd16;
  if (cmd == OCP_RDEX || cmd == OCP_RDL || cmd == OCP_WRC) len = (r < 94) ? 5'd1 : 5'd2;
  x = ocp_xs(x); r = x % 100;
  seq = (r < 60) ? OCP_INCR : (r < 80) ? OCP_WRAP : (r < 95) ? OCP_STRM : OCP_XOR;
  if (seq == OCP_WRAP && x[12]) len = (len < 3) ? 5'd2 : (len < 6) ? 5'd4 : (len < 12) ? 5'd8 : 5'd16;
  x = ocp_xs(x); r = x % 100;
  addr = (r < 40) ? {26'h0, 2'b01, x[5:2], 2'b00} : {22'h0, x[9:2], 2'b00};   // hot words 0x40-0x7C
  if (r >= 92) addr = (r < 96) ? {22'h0, x[9:0]} | 32'h1 : 32'h400 + {x[7:2], 2'b00};
  x = ocp_xs(x);
  inj = (x[4:0] < 3) ? 2'(1 + x[6:5] % 3) : OCP_INJ_NONE;
  gap = (x[9:8] == 0) ? x[12:10] : 3'd0;
  build();
endfunction
""",
    drv_desc="one burst per item, beat by beat on SCmdAccept, responses collected with a random MRespAccept",
    drv_idle="""
vif.drv_cb.mcmd <= 3'd0; vif.drv_cb.maddr <= '0; vif.drv_cb.mdata <= '0; vif.drv_cb.mbyteen <= '0;
vif.drv_cb.mburstlength <= 5'd1; vif.drv_cb.mburstseq <= '0; vif.drv_cb.mreqlast <= 1'b0; vif.drv_cb.mrespaccept <= 1'b1;
""",
    drv_item="""
begin
  int unsigned sent = 0, got = 0, to = 0, n = t.mcmd.size(), need = 0;
  foreach (t.mcmd[k]) if (!ocp_posted(t.mcmd[k])) need++;
  t.resp.delete(); t.rdata.delete(); t.rlast_ok = 1;
  repeat (t.gap) @(vif.drv_cb);
  while ((sent < n || got < need) && to < cfg.timeout_cycles) begin
    if (sent < n) begin
      vif.drv_cb.mcmd <= t.mcmd[sent]; vif.drv_cb.maddr <= t.maddr[sent]; vif.drv_cb.mdata <= t.wdata[sent];
      vif.drv_cb.mbyteen <= t.byteen[sent]; vif.drv_cb.mburstlength <= t.len; vif.drv_cb.mburstseq <= t.seq;
      vif.drv_cb.mreqlast <= t.mlast[sent];
    end else vif.drv_cb.mcmd <= 3'd0;
    vif.drv_cb.mrespaccept <= ($urandom_range(99) < cfg.respaccept_pct);
    @(vif.drv_cb); to++;
    if (vif.drv_cb.sresp !== 2'd0 && vif.drv_cb.mrespaccept === 1'b1) begin
      t.resp.push_back(vif.drv_cb.sresp); t.rdata.push_back(vif.drv_cb.sdata);
      if (vif.drv_cb.sresplast !== (got == need - 1)) t.rlast_ok = 0;
      got++; to = 0;
    end
    if (sent < n && vif.drv_cb.scmdaccept === 1'b1) begin sent++; to = 0; end
  end
  if (sent < n || got < need) `uvm_error("TIMEOUT", "OCP: burst did not complete")
  vif.drv_cb.mcmd <= 3'd0; vif.drv_cb.mreqlast <= 1'b0; vif.drv_cb.mrespaccept <= 1'b1;
end
""",
    mon_desc="bursts rebuilt beat by beat (MBurstLength of the first beat), responses paired in order",
    mon_members="""ocp_transaction cur, wq[$];   // burst being requested, bursts waiting for responses
int unsigned left = 0;""",
    mon_tasks="""
function void drain();
  while (wq.size() != 0 && wq[0].need == 0 && wq[0] != cur) publish(wq.pop_front());
endfunction""",
    mon_run="""
forever begin
  @(vif.mon_cb);
  if (vif.mon_cb.rst_n !== 1'b1) begin cur = null; wq.delete(); left = 0; continue; end
  // responses go to the oldest burst still waiting for one
  if (vif.mon_cb.sresp != OCP_NULL && vif.mon_cb.mrespaccept) begin
    ocp_transaction o;
    foreach (wq[i]) if (wq[i].need != 0) begin o = wq[i]; break; end
    if (o == null) `uvm_error("MON", "OCP response with no request waiting for one")
    else begin
      o.resp.push_back(vif.mon_cb.sresp); o.rdata.push_back(vif.mon_cb.sdata);
      if (vif.mon_cb.sresplast != (o.need == 1 && (o != cur))) o.rlast_ok = 0;
      o.need--;
    end
  end
  if (vif.mon_cb.mcmd != OCP_IDLE && vif.mon_cb.scmdaccept) begin
    if (cur == null) begin
      cur = ocp_transaction::type_id::create("t");
      cur.cmd = vif.mon_cb.mcmd; cur.addr = vif.mon_cb.maddr; cur.len = vif.mon_cb.mburstlength;
      cur.seq = vif.mon_cb.mburstseq; cur.rlast_ok = 1;
      left = cur.nbeats();
      wq.push_back(cur);
    end
    cur.mcmd.push_back(vif.mon_cb.mcmd); cur.maddr.push_back(vif.mon_cb.maddr); cur.mlast.push_back(vif.mon_cb.mreqlast);
    cur.wdata.push_back(ocp_write(vif.mon_cb.mcmd) ? vif.mon_cb.mdata : 32'h0);
    cur.byteen.push_back(ocp_write(vif.mon_cb.mcmd) ? vif.mon_cb.mbyteen : 4'hF);
    if (!ocp_posted(vif.mon_cb.mcmd)) cur.need++;
    left--;
    if (left == 0) cur = null;
  end
  drain();
end
""",
    sb_members="""bit [31:0] mem [256];   // reset value 0
bit lock = 0, resv = 0;
bit [31:0] lock_a, resv_a;""",
    predict="""
begin
  int unsigned n = t.mcmd.size(), nl = t.nbeats();
  t.resp.delete(); t.rdata.delete(); t.rlast_ok = 1;
  for (int unsigned k = 0; k < n; k++) begin
    bit [2:0] c = t.mcmd[k];
    bit [31:0] a = t.maddr[k], rd = 0;
    bit e = (a[1:0] != 0) || (a[31:10] != 0), wr = 0;
    bit [1:0] rs;
    if (t.len == 0 || !(t.seq inside {OCP_INCR, OCP_WRAP, OCP_STRM})) e = 1;
    if (t.seq == OCP_WRAP && (t.len & (t.len - 1)) != 0) e = 1;
    if (c inside {OCP_RDEX, OCP_RDL, OCP_WRC} && t.len != 1) e = 1;
    if (k == 0) begin
      if (lock && !((c == OCP_WR || c == OCP_WRNP) && a == lock_a && t.len == 1)) e = 1;
      lock = 0;
    end else if (c != t.cmd || a != ocp_baddr(t.addr, k, t.len, t.seq)) e = 1;
    if (t.mlast[k] != (k == nl - 1)) e = 1;
    rs = e ? OCP_SERR : OCP_DVA;
    if (!e) begin
      case (c)
        OCP_WR, OCP_WRNP, OCP_BCST: wr = 1;
        OCP_RD:   rd = mem[a[9:2]];
        OCP_RDEX: begin rd = mem[a[9:2]]; lock = 1; lock_a = a; end
        OCP_RDL:  begin rd = mem[a[9:2]]; resv = 1; resv_a = a; end
        OCP_WRC:  begin if (resv && resv_a == a) wr = 1; else rs = OCP_FAIL; resv = 0; end
        default: ;
      endcase
      if (wr) begin
        mem[a[9:2]] = ocp_merge(mem[a[9:2]], t.wdata[k], t.byteen[k]);
        if (resv && resv_a == a) resv = 0;
      end
    end
    if (!ocp_posted(c)) begin t.resp.push_back(rs); t.rdata.push_back(rd); end
  end
end
""",
    checks="""
if (t.mcmd.size() != t.nbeats()) fail(t, $sformatf("%0d beats for MBurstLength %0d", t.mcmd.size(), t.len));
""",
    coverage="""
cp_cmd   : coverpoint tr.cmd { bins wr = {OCP_WR}; bins rd = {OCP_RD}; bins rdex = {OCP_RDEX}; bins rdl = {OCP_RDL};
                               bins wrnp = {OCP_WRNP}; bins wrc = {OCP_WRC}; bins bcst = {OCP_BCST}; }
cp_len   : coverpoint tr.len { bins zero = {0}; bins single = {1}; bins short_ = {[2:7]}; bins mid = {[8:15]}; bins max = {16}; }
cp_seq   : coverpoint tr.seq { bins incr = {OCP_INCR}; bins wrap = {OCP_WRAP}; bins strm = {OCP_STRM};
                               bins unsupported = {1, 3, 4, 6, 7}; }
cp_resp  : coverpoint tr.resp0() { bins none = {OCP_NULL}; bins dva = {OCP_DVA}; bins fail = {OCP_FAIL}; bins err = {OCP_SERR}; }
cp_range : coverpoint (tr.addr[31:10] != 0) { bins mem = {0}; bins above = {1}; }
cp_inj   : coverpoint tr.mcmd_changed() { bins same = {0}; bins changed = {1}; }
""",
    directed="""
// every command on a single word, byte enables, every sequence
t = item(); t.cmd = OCP_RD;   t.addr = 32'h3C; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_WRNP; t.addr = 32'h00; t.len = 1; t.seed = 32'h11; t.build(); send(t);
t = item(); t.cmd = OCP_WR;   t.addr = 32'h04; t.len = 1; t.seed = 32'h12; t.build(); send(t);
t = item(); t.cmd = OCP_BCST; t.addr = 32'h08; t.len = 1; t.seed = 32'h13; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h00; t.len = 4; t.build(); send(t);
t = item(); t.cmd = OCP_WRNP; t.addr = 32'h108; t.len = 4; t.seq = OCP_WRAP; t.seed = 32'h14; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h100; t.len = 4; t.build(); send(t);
t = item(); t.cmd = OCP_WR;   t.addr = 32'h204; t.len = 2; t.seq = OCP_WRAP; t.seed = 32'h15; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h200; t.len = 8; t.seq = OCP_WRAP; t.build(); send(t);
t = item(); t.cmd = OCP_WRNP; t.addr = 32'h300; t.len = 3; t.seq = OCP_STRM; t.seed = 32'h16; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h300; t.len = 3; t.seq = OCP_STRM; t.build(); send(t);
t = item(); t.cmd = OCP_WRNP; t.addr = 32'h380; t.len = 16; t.seed = 32'h17; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h380; t.len = 16; t.build(); send(t);
// ERR: address, length 0, unsupported sequence, WRAP 3, injected faults
t = item(); t.cmd = OCP_RD;   t.addr = 32'h02; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h400; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_WRNP; t.addr = 32'h3F8; t.len = 4; t.seed = 32'h18; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h10; t.len = 0; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h10; t.len = 2; t.seq = OCP_XOR; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h10; t.len = 3; t.seq = OCP_WRAP; t.build(); send(t);
for (int i = 1; i < 4; i++) begin
  t = item(); t.cmd = (i == 3) ? OCP_RD : OCP_WRNP; t.addr = 32'h40; t.len = 4; t.inj = i; t.seed = 32'h20 + i; t.build(); send(t);
  t = item(); t.cmd = OCP_RD; t.addr = 32'h40; t.len = 4; t.build(); send(t);
end
// RDEX lock: proper write, then a read, a write elsewhere, a burst
t = item(); t.cmd = OCP_RDEX; t.addr = 32'h80; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_WR;   t.addr = 32'h80; t.len = 1; t.seed = 32'h31; t.build(); send(t);
t = item(); t.cmd = OCP_RDEX; t.addr = 32'h80; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_RD;   t.addr = 32'h80; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_RDEX; t.addr = 32'h84; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_WRNP; t.addr = 32'h88; t.len = 1; t.seed = 32'h32; t.build(); send(t);
t = item(); t.cmd = OCP_RDEX; t.addr = 32'h84; t.len = 2; t.build(); send(t);
// RDL / WRC reservation
t = item(); t.cmd = OCP_RDL; t.addr = 32'hC0; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_WRC; t.addr = 32'hC0; t.len = 1; t.seed = 32'h41; t.build(); send(t);
t = item(); t.cmd = OCP_WRC; t.addr = 32'hC0; t.len = 1; t.seed = 32'h42; t.build(); send(t);
t = item(); t.cmd = OCP_RDL; t.addr = 32'hC0; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_WR;  t.addr = 32'hC0; t.len = 1; t.seed = 32'h43; t.build(); send(t);
t = item(); t.cmd = OCP_WRC; t.addr = 32'hC0; t.len = 1; t.seed = 32'h44; t.build(); send(t);
t = item(); t.cmd = OCP_RDL; t.addr = 32'hC4; t.len = 1; t.build(); send(t);
t = item(); t.cmd = OCP_WRC; t.addr = 32'hC0; t.len = 1; t.seed = 32'h45; t.build(); send(t);
t = item(); t.cmd = OCP_RDL; t.addr = 32'hC4; t.len = 2; t.build(); send(t);
t = item(); t.cmd = OCP_RD;  t.addr = 32'hC0; t.len = 1; t.build(); send(t);
""",
    drain_ns=3000,
    model=MODEL,
    sva=SVA,
    smoke=SMOKE,
    ral=dict(
        n_regs=16,
        desc="ocp_model memory words 0..15 (MAddr 0x00-0x3C), reset 0",
        reg2bus="""
t.cmd  = (rw.kind == UVM_WRITE) ? OCP_WRNP : OCP_RD;
t.addr = rw.addr[31:0];
t.len  = 1;
t.seq  = OCP_INCR;
t.inj  = OCP_INJ_NONE;
t.build();
if (rw.kind == UVM_WRITE) begin t.wdata[0] = rw.data[31:0]; t.byteen[0] = 4'hF; end
""",
        bus2reg="""
rw.kind   = ocp_write(t.cmd) ? UVM_WRITE : UVM_READ;
rw.addr   = t.addr;
rw.data   = ocp_write(t.cmd) ? t.wdata[0] : (t.rdata.size() != 0 ? t.rdata[0] : 32'h0);
rw.status = (ocp_posted(t.cmd) || (t.resp.size() != 0 && t.resp[0] == OCP_DVA)) ? UVM_IS_OK : UVM_NOT_OK;
""",
    ),
)
