# Avalon-ST packet source + sink (Intel Avalon Interface Specifications,
# Avalon Streaming): 32-bit data of four symbols with startofpacket,
# endofpacket, empty, channel (maxChannel = 2) and error (bit 0: CRC error,
# bit 1: overflow / truncation). The input side has readyLatency = 1, the
# output side readyLatency = 0.
#
# tb/top_tb.sv avalon_st_model (store-and-forward packet buffer):
#   * input readyLatency 1: a beat is transferred when asi_valid is high and
#     asi_ready was high the clock before. asi_ready drops (an LFSR also drops
#     it) while a packet is being output; one beat that was already allowed by
#     the last ready clock is kept in a holding register (ready allowance) and
#     processed first when the output is done.
#   * packet rules: a beat without startofpacket outside a packet is dropped;
#     startofpacket inside a packet aborts that packet (nothing is output); a
#     packet on a channel above maxChannel (3) is dropped. The channel is taken
#     from the startofpacket beat.
#   * up to 16 beats are stored; the rest of a longer packet is dropped and the
#     packet is output with error[1] set and empty = 0 (truncated).
#   * the error bits of every input beat are ORed and output on the
#     endofpacket beat only; empty is output on the endofpacket beat only.
#   * output readyLatency 0: aso_valid with data held until aso_ready, an LFSR
#     adds idle clocks between beats.
from _lib import wait_cb

MODEL = """
module avalon_st_model (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        asi_valid,
  input  logic [31:0] asi_data,
  input  logic        asi_startofpacket,
  input  logic        asi_endofpacket,
  input  logic [1:0]  asi_empty,
  input  logic [1:0]  asi_channel,
  input  logic [1:0]  asi_error,
  output logic        asi_ready,
  output logic        aso_valid,
  output logic [31:0] aso_data,
  output logic        aso_startofpacket,
  output logic        aso_endofpacket,
  output logic [1:0]  aso_empty,
  output logic [1:0]  aso_channel,
  output logic [1:0]  aso_error,
  input  logic        aso_ready
);
  logic [31:0] pbuf [0:15];
  logic [4:0]  n;                      // beats stored
  logic        open, outp;
  logic [1:0]  ch, perr, oemp;
  logic [3:0]  oi;                     // output beat being presented
  logic        rdy_d;                  // asi_ready of the previous clock
  logic [7:0]  lfsr;
  // holding register for the beat allowed by the last ready clock
  logic        h_v, h_sop, h_eop;
  logic [31:0] h_d;
  logic [1:0]  h_emp, h_ch, h_err;
  // beat being processed (from the bus or from the holding register)
  logic        b_v, b_sop, b_eop, xfer, done, outp_n, h_n;
  logic [31:0] b_d;
  logic [1:0]  b_emp, b_ch, b_err;
  logic [3:0]  ol, oi_n;               // last output beat, beat to present

  assign xfer = asi_valid && rdy_d;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < 16; i++) pbuf[i] <= 32'h0;
      n <= 5'd0; open <= 1'b0; outp <= 1'b0; ch <= 2'd0; perr <= 2'd0; oemp <= 2'd0; oi <= 4'd0;
      rdy_d <= 1'b0; asi_ready <= 1'b0; lfsr <= 8'h6B;
      h_v <= 1'b0; h_sop <= 1'b0; h_eop <= 1'b0; h_d <= 32'h0; h_emp <= 2'd0; h_ch <= 2'd0; h_err <= 2'd0;
      aso_valid <= 1'b0; aso_data <= 32'h0; aso_startofpacket <= 1'b0; aso_endofpacket <= 1'b0;
      aso_empty <= 2'd0; aso_channel <= 2'd0; aso_error <= 2'd0;
    end else begin
      lfsr  <= {lfsr[6:0], lfsr[7] ^ lfsr[5] ^ lfsr[4] ^ lfsr[3]};
      rdy_d <= asi_ready;
      outp_n = outp; h_n = h_v; done = 1'b0;
      // ---- output: readyLatency 0, data held until aso_ready; oi is the beat presented
      ol = (n > 5'd16) ? 4'd15 : 4'(n - 5'd1);
      oi_n = oi;
      if (outp) begin
        if (aso_valid && aso_ready) begin
          if (aso_endofpacket) begin
            aso_valid <= 1'b0; aso_endofpacket <= 1'b0; aso_startofpacket <= 1'b0; outp_n = 1'b0; n <= 5'd0;
          end else oi_n = oi + 4'd1;
        end
        if (outp_n && (!aso_valid || aso_ready)) begin
          if (lfsr[2] && lfsr[6]) aso_valid <= 1'b0;
          else begin
            aso_valid <= 1'b1;
            aso_data  <= pbuf[oi_n];
            aso_startofpacket <= (oi_n == 4'd0);
            aso_endofpacket   <= (oi_n == ol);
            aso_channel <= ch;
            aso_empty <= (oi_n == ol) ? oemp : 2'd0;
            aso_error <= (oi_n == ol) ? perr : 2'd0;
          end
        end
        oi <= oi_n;
      end
      // ---- input beat: from the holding register once the output is done, else from the bus
      b_v = 1'b0; b_sop = 1'b0; b_eop = 1'b0; b_d = 32'h0; b_emp = 2'd0; b_ch = 2'd0; b_err = 2'd0;
      if (!outp && h_v) begin
        b_v = 1'b1; b_sop = h_sop; b_eop = h_eop; b_d = h_d; b_emp = h_emp; b_ch = h_ch; b_err = h_err; h_n = 1'b0;
      end else if (xfer) begin
        if (outp) begin
          h_n = 1'b1; h_sop <= asi_startofpacket; h_eop <= asi_endofpacket; h_d <= asi_data;
          h_emp <= asi_empty; h_ch <= asi_channel; h_err <= asi_error;
        end else begin
          b_v = 1'b1; b_sop = asi_startofpacket; b_eop = asi_endofpacket; b_d = asi_data;
          b_emp = asi_empty; b_ch = asi_channel; b_err = asi_error;
        end
      end
      if (b_v) begin
        if (b_sop) begin
          // a new packet (an open one is aborted)
          pbuf[0] <= b_d; n <= 5'd1; ch <= b_ch; perr <= b_err; open <= !b_eop;
          if (b_eop) begin done = 1'b1; oemp <= b_emp; end
          if (b_eop && b_ch != 2'd3) begin outp_n = 1'b1; perr <= b_err; end
          if (b_eop) n <= (b_ch != 2'd3) ? 5'd1 : 5'd0;
        end else if (open) begin
          if (n < 5'd16) begin pbuf[n[3:0]] <= b_d; n <= n + 5'd1; end
          else n <= 5'd17;
          perr <= perr | b_err;
          if (b_eop) begin
            open <= 1'b0; done = 1'b1;
            oemp <= (n >= 5'd16) ? 2'd0 : b_emp;
            perr <= perr | b_err | {(n >= 5'd16), 1'b0};
            if (ch != 2'd3) outp_n = 1'b1;
            else n <= 5'd0;
          end
        end
        // a beat outside a packet is dropped
      end
      if (done && outp_n) oi <= 4'd0;
      outp <= outp_n; h_v <= h_n;
      asi_ready <= !outp_n && !h_n && !(lfsr[0] && lfsr[3] && lfsr[5]);
    end
  end
endmodule
"""

SVA = """
logic in_out;            // inside an output packet
always @(posedge clk or negedge rst_n)
  if (!rst_n) in_out <= 1'b0;
  else if (aso_valid && aso_ready) in_out <= !aso_endofpacket;
logic in_pkt;            // inside an input packet
logic [1:0] in_ch;
always @(posedge clk or negedge rst_n)
  if (!rst_n) begin in_pkt <= 1'b0; in_ch <= 2'd0; end
  else if (asi_valid && $past(asi_ready)) begin
    if (asi_startofpacket) in_ch <= asi_channel;
    in_pkt <= (in_pkt || asi_startofpacket) && !asi_endofpacket;
  end
// no X on the sink's outputs out of reset
assert property (@(posedge clk) disable iff (!rst_n) !$isunknown({asi_ready, aso_valid}))
  else $error("Avalon-ST: X on asi_ready / aso_valid");
assert property (@(posedge clk) disable iff (!rst_n) aso_valid |->
                 !$isunknown({aso_data, aso_startofpacket, aso_endofpacket, aso_empty, aso_channel, aso_error}))
  else $error("Avalon-ST: X on the output beat");
// input source rules (readyLatency 1)
assert property (@(posedge clk) disable iff (!rst_n) asi_valid |-> $past(asi_ready))
  else $error("Avalon-ST: asi_valid without asi_ready the clock before (readyLatency 1)");
assert property (@(posedge clk) disable iff (!rst_n) asi_valid && in_pkt && !asi_startofpacket |-> asi_channel == in_ch)
  else $error("Avalon-ST: channel changed inside a packet");
assert property (@(posedge clk) disable iff (!rst_n) asi_valid && !asi_endofpacket |-> asi_empty == 2'd0)
  else $error("Avalon-ST: empty set on a beat that is not endofpacket");
// output rules (readyLatency 0)
assert property (@(posedge clk) disable iff (!rst_n) aso_valid && !aso_ready |=>
                 aso_valid && $stable({aso_data, aso_startofpacket, aso_endofpacket, aso_empty, aso_channel, aso_error}))
  else $error("Avalon-ST: output beat changed or dropped before aso_ready");
assert property (@(posedge clk) disable iff (!rst_n) aso_valid && in_out |-> !aso_startofpacket)
  else $error("Avalon-ST: startofpacket inside an output packet");
assert property (@(posedge clk) disable iff (!rst_n) aso_valid && !in_out |-> aso_startofpacket)
  else $error("Avalon-ST: output beat outside a packet");
assert property (@(posedge clk) disable iff (!rst_n) aso_valid && !aso_endofpacket |-> aso_empty == 2'd0 && aso_error == 2'd0)
  else $error("Avalon-ST: empty / error on an output beat that is not endofpacket");
assert property (@(posedge clk) disable iff (!rst_n) aso_valid |-> aso_channel != 2'd3)
  else $error("Avalon-ST: output channel above maxChannel");
cover property (@(posedge clk) disable iff (!rst_n) asi_valid && asi_endofpacket ##1 asi_valid && !asi_ready);
cover property (@(posedge clk) disable iff (!rst_n) aso_valid && aso_endofpacket && aso_error[1]);
cover property (@(posedge clk) disable iff (!rst_n) aso_valid && !aso_ready ##1 aso_valid && aso_ready);
cover property (@(posedge clk) disable iff (!rst_n) asi_valid && in_pkt && asi_startofpacket);
"""

SMOKE = """
int checks = 0;
int fails  = 0;

logic clk = 1'b0;
logic rst_n = 1'b0;
logic        asi_valid = 0, asi_sop = 0, asi_eop = 0, aso_ready = 1;
logic [31:0] asi_data = 0;
logic [1:0]  asi_empty = 0, asi_channel = 0, asi_error = 0;
wire         asi_ready, aso_valid, aso_sop, aso_eop;
wire  [31:0] aso_data;
wire  [1:0]  aso_empty, aso_channel, aso_error;

always #5 clk = ~clk;

avalon_st_model u_dut (.clk(clk), .rst_n(rst_n), .asi_valid(asi_valid), .asi_data(asi_data),
  .asi_startofpacket(asi_sop), .asi_endofpacket(asi_eop), .asi_empty(asi_empty), .asi_channel(asi_channel),
  .asi_error(asi_error), .asi_ready(asi_ready), .aso_valid(aso_valid), .aso_data(aso_data),
  .aso_startofpacket(aso_sop), .aso_endofpacket(aso_eop), .aso_empty(aso_empty), .aso_channel(aso_channel),
  .aso_error(aso_error), .aso_ready(aso_ready));

task automatic chk(input bit ok, input string msg);
  checks++;
  if (!ok) begin fails++; $display("  [FAIL] %s", msg); end
endtask

// output log and ready history, filled at every posedge
logic [31:0] o_d [0:1023];
logic        o_s [0:1023];
logic        o_e [0:1023];
logic [1:0]  o_m [0:1023];
logic [1:0]  o_c [0:1023];
logic [1:0]  o_r [0:1023];
int no = 0, nin = 0, n_nrdy = 0, n_ogap = 0, hold_bad = 0, rl_bad = 0;
logic rp = 0;                     // asi_ready during the clock that just ended
logic ov_p = 0, or_p = 0;
logic [31:0] od_p;
always @(posedge clk) begin
  if (aso_valid && aso_ready) begin
    o_d[no % 1024] = aso_data; o_s[no % 1024] = aso_sop; o_e[no % 1024] = aso_eop;
    o_m[no % 1024] = aso_empty; o_c[no % 1024] = aso_channel; o_r[no % 1024] = aso_error; no++;
  end
  if (asi_valid && rp) nin++;
  if (asi_valid && !rp) rl_bad++;
  if (rst_n && !asi_ready) n_nrdy++;
  if (ov_p && !or_p && (!aso_valid || aso_data != od_p)) hold_bad++;
  if (rst_n && !aso_valid) n_ogap++;
  ov_p = aso_valid; or_p = aso_ready; od_p = aso_data;
  rp = asi_ready;
end

task automatic idle(input int n); repeat (n) @(negedge clk); endtask
// one beat, presented only in a clock that follows a ready clock (readyLatency 1)
task automatic beat(input logic [31:0] d, input logic s, input logic e, input logic [1:0] m, input logic [1:0] c,
                    input logic [1:0] r);
  int t = 0;
  while (!rp && t < 200) begin asi_valid = 0; @(negedge clk); t++; end
  asi_valid = 1; asi_data = d; asi_sop = s; asi_eop = e; asi_empty = m; asi_channel = c; asi_error = r;
  @(negedge clk);
  asi_valid = 0; asi_sop = 0; asi_eop = 0; asi_empty = 0; asi_error = 0;
endtask
// packet of n beats d0, d0 + 1, ...; error r on beat rb; mal 1: no startofpacket, 2: no endofpacket
task automatic pkt(input int n, input logic [31:0] d0, input logic [1:0] c, input logic [1:0] m,
                   input int rb, input logic [1:0] r, input int mal);
  for (int i = 0; i < n; i++)
    beat(d0 + i, (i == 0) && mal != 1, (i == n - 1) && mal != 2, (i == n - 1) ? m : 2'd0, c, (i == rb) ? r : 2'd0);
endtask
task automatic drain();
  int q = 0;
  while (q < 24) begin @(negedge clk); if (aso_valid) q = 0; else q++; end
endtask
int o0;
// output beats k .. k + n - 1 since o0 carry d0 + i, SOP on the first, EOP on the last, channel c
function automatic bit outp(input int k, input int n, input logic [31:0] d0, input logic [1:0] c);
  outp = 1;
  for (int i = 0; i < n; i++)
    if (o_d[(o0 + k + i) % 1024] != d0 + i || o_s[(o0 + k + i) % 1024] != (i == 0) ||
        o_e[(o0 + k + i) % 1024] != (i == n - 1) || o_c[(o0 + k + i) % 1024] != c) outp = 0;
endfunction
// empty / error on the last beat, none before
function automatic bit tail(input int k, input int n, input logic [1:0] m, input logic [1:0] r);
  tail = (o_m[(o0 + k + n - 1) % 1024] == m) && (o_r[(o0 + k + n - 1) % 1024] == r);
  for (int i = 0; i < n - 1; i++) if (o_m[(o0 + k + i) % 1024] != 0 || o_r[(o0 + k + i) % 1024] != 0) tail = 0;
endfunction

initial begin
  idle(3);
  chk(!asi_ready && !aso_valid, "idle in reset");
  // a beat in the first clock out of reset: asi_ready was low before it
  @(negedge clk); rst_n = 1; asi_valid = 1; asi_sop = 1; asi_eop = 1; asi_data = 32'hDEAD;
  @(negedge clk); asi_valid = 0; asi_sop = 0; asi_eop = 0;
  idle(4);
  chk(asi_ready || rp, "ready after reset");
  chk(no == 0, "the beat sent without a ready clock was not taken");

  // ---- single beat, then a packet with empty and an error bit
  o0 = no; pkt(1, 32'hA0, 2'd0, 2'd2, -1, 2'd0, 0); drain();
  chk(no == o0 + 1 && outp(0, 1, 32'hA0, 2'd0) && tail(0, 1, 2'd2, 2'd0), "one-beat packet: SOP + EOP, empty 2");
  o0 = no; pkt(5, 32'hB0, 2'd1, 2'd3, 2, 2'd1, 0); drain();
  chk(no == o0 + 5 && outp(0, 5, 32'hB0, 2'd1), "5-beat packet on channel 1");
  chk(tail(0, 5, 2'd3, 2'd1), "error of beat 2 and empty 3 on the endofpacket beat only");
  o0 = no; pkt(2, 32'hB8, 2'd1, 2'd0, -1, 2'd0, 1); drain();
  chk(no == o0, "endofpacket closed the packet: later beats without startofpacket are dropped");
  o0 = no; pkt(3, 32'hC0, 2'd2, 2'd1, 0, 2'd2, 0); drain();
  chk(no == o0 + 3 && outp(0, 3, 32'hC0, 2'd2) && tail(0, 3, 2'd1, 2'd2), "channel 2 (maxChannel), error[1] on beat 0");
  // ---- 16 beats is the limit, 20 beats are truncated
  o0 = no; pkt(16, 32'h100, 2'd0, 2'd1, -1, 2'd0, 0); drain();
  chk(no == o0 + 16 && outp(0, 16, 32'h100, 2'd0) && tail(0, 16, 2'd1, 2'd0), "16 beats pass whole");
  o0 = no; pkt(20, 32'h200, 2'd1, 2'd2, 18, 2'd1, 0); drain();
  chk(no == o0 + 16 && outp(0, 16, 32'h200, 2'd1), "20 beats: the first 16 are output");
  chk(tail(0, 16, 2'd0, 2'd3), "truncated: error[1], the dropped beat's error[0], empty 0");
  o0 = no; pkt(17, 32'h300, 2'd0, 2'd3, -1, 2'd0, 0); drain();
  chk(no == o0 + 16 && tail(0, 16, 2'd0, 2'd2), "17 beats: truncated");
  // ---- dropped and aborted packets
  o0 = no; pkt(2, 32'h400, 2'd3, 2'd0, -1, 2'd0, 0); drain();
  chk(no == o0, "channel 3 above maxChannel: dropped");
  o0 = no; pkt(3, 32'h500, 2'd0, 2'd0, -1, 2'd0, 1); pkt(1, 32'h510, 2'd0, 2'd0, -1, 2'd0, 0); drain();
  chk(no == o0 + 1 && outp(0, 1, 32'h510, 2'd0), "beats without startofpacket dropped, the next packet passes");
  o0 = no; pkt(4, 32'h600, 2'd1, 2'd0, 1, 2'd1, 2); pkt(2, 32'h610, 2'd2, 2'd1, -1, 2'd0, 0); drain();
  chk(no == o0 + 2 && outp(0, 2, 32'h610, 2'd2) && tail(0, 2, 2'd1, 2'd0),
      "startofpacket inside a packet: the open packet is aborted, its error not carried");
  o0 = no; pkt(1, 32'h700, 2'd3, 2'd0, -1, 2'd0, 0); pkt(1, 32'h710, 2'd1, 2'd0, -1, 2'd0, 0); drain();
  chk(no == o0 + 1 && outp(0, 1, 32'h710, 2'd1), "one-beat packet on channel 3 dropped");

  // ---- readyLatency 1: ready drops after an endofpacket, the beat already allowed is kept
  begin : rl
    o0 = no;
    while (!(rp && asi_ready)) @(negedge clk);
    // beat of a one-beat packet, and right behind it the first beat of the next packet
    asi_valid = 1; asi_data = 32'h800; asi_sop = 1; asi_eop = 1; asi_channel = 2'd0; asi_empty = 2'd1;
    @(negedge clk);
    chk(rp, "asi_ready was high in the endofpacket clock: one more beat allowed");
    asi_data = 32'h810; asi_sop = 1; asi_eop = 0; asi_channel = 2'd2; asi_empty = 0;
    @(negedge clk);
    chk(!rp, "asi_ready low the clock after endofpacket");
    asi_valid = 0; asi_sop = 0;
    pkt(2, 32'h811, 2'd2, 2'd2, -1, 2'd0, 1);       // continues the held packet (no startofpacket)
    drain();
    chk(no == o0 + 4 && outp(0, 1, 32'h800, 2'd0) && outp(1, 3, 32'h810, 2'd2) && tail(1, 3, 2'd2, 2'd0),
        "the beat in the ready allowance was not lost");
    chk(rl_bad == 1, "the source honoured readyLatency 1 (only the deliberate beat after reset broke it)");
  end

  // ---- output back-pressure: beats held while aso_ready is low
  o0 = no; aso_ready = 0;
  pkt(4, 32'h900, 2'd1, 2'd0, -1, 2'd0, 0);
  idle(6);
  chk(no == o0 && aso_valid && aso_sop && aso_data == 32'h900, "first beat presented and held");
  aso_ready = 1; @(negedge clk); aso_ready = 0; idle(4);
  chk(no == o0 + 1 && aso_valid && aso_data == 32'h901 && !aso_sop, "second beat held");
  aso_ready = 1; drain();
  chk(no == o0 + 4 && outp(0, 4, 32'h900, 2'd1) && hold_bad == 0, "output held stable until aso_ready");
  // back to back: four packets, the input waits for each output
  o0 = no;
  for (int i = 0; i < 4; i++) pkt(3, 32'hA00 + 32'(16 * i), 2'(i % 3), 2'(i), -1, 2'd0, 0);
  drain();
  chk(no == o0 + 12 && outp(0, 3, 32'hA00, 2'd0) && outp(3, 3, 32'hA10, 2'd1) && outp(6, 3, 32'hA20, 2'd2) &&
      outp(9, 3, 32'hA30, 2'd0) && tail(9, 3, 2'd3, 2'd0), "four packets in order");
  chk(n_nrdy == 197 && n_ogap == 481 && nin == 98, $sformatf("ready low %0d, output idle %0d, beats in %0d", n_nrdy, n_ogap, nin));

  // ---- reset inside a packet
  pkt(3, 32'hB00, 2'd0, 2'd0, -1, 2'd0, 2);
  @(negedge clk); rst_n = 0; idle(2);
  chk(!aso_valid && !asi_ready, "reset: no output, not ready");
  rst_n = 1; idle(3);
  o0 = no; pkt(2, 32'hC00, 2'd0, 2'd0, -1, 2'd0, 1); pkt(1, 32'hC10, 2'd1, 2'd0, -1, 2'd0, 0); drain();
  chk(no == o0 + 1 && outp(0, 1, 32'hC10, 2'd1), "reset closed the open packet: beats without SOP dropped");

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
    vip="Avalon_ST-UVM-VIP", p="avalon_st", P="Avalon-ST", dir="avalon_st", family="Interconnect",
    desc="Intel Avalon-ST packet VIP: startofpacket / endofpacket, empty, channel (maxChannel 2), error bits, "
         "readyLatency 1 on the source side with the ready allowance, readyLatency 0 sink with back-pressure.",
    about="""
The DUT model is a store-and-forward packet buffer. Its input has readyLatency 1:
the driver presents a beat only in a clock that follows a ready clock, and the
model keeps the one beat that the last ready clock still allowed. It applies
the packet rules (beats outside a packet dropped, startofpacket inside a packet
aborts it, channel above maxChannel dropped, more than 16 beats truncated with
error[1]) and outputs each packet with empty and the ORed error bits on the
endofpacket beat, at readyLatency 0 under random aso_ready back-pressure. The
monitor rebuilds input packets with the same rules, pairs each with its output
packet (or none), and the scoreboard predicts the output beats, empty, error
and channel of every packet.""",
    timeout=400,
    ports=[
        ("in", "logic", "asi_valid"), ("in", "logic [31:0]", "asi_data"), ("in", "logic", "asi_startofpacket"),
        ("in", "logic", "asi_endofpacket"), ("in", "logic [1:0]", "asi_empty"), ("in", "logic [1:0]", "asi_channel"),
        ("in", "logic [1:0]", "asi_error"), ("out", "logic", "asi_ready"),
        ("out", "logic", "aso_valid"), ("out", "logic [31:0]", "aso_data"), ("out", "logic", "aso_startofpacket"),
        ("out", "logic", "aso_endofpacket"), ("out", "logic [1:0]", "aso_empty"), ("out", "logic [1:0]", "aso_channel"),
        ("out", "logic [1:0]", "aso_error"), ("in", "logic", "aso_ready"),
    ],
    defs="""
// packet outcome: output, dropped (no startofpacket, or channel above maxChannel), aborted (no endofpacket)
localparam bit [1:0] AST_OUT = 2'd0, AST_DROP = 2'd1, AST_ABORT = 2'd2;
localparam int unsigned AST_MAX_BEATS = 16;
""",
    cfg="""int unsigned aso_ready_pct = 70;   // sink ready probability (back-pressure)
int unsigned max_channel   = 2;""",
    fields=[
        ("bit [31:0]", "data", "req", "q"),        # packet beats into asi_*
        ("bit [1:0]", "channel", "req"),
        ("bit [1:0]", "empty", "req"),             # on endofpacket
        ("bit [1:0]", "perr", "req"),              # error bits on beat err_beat
        ("bit [4:0]", "err_beat", "req"),
        ("bit [1:0]", "mal", "req"),               # 0 well formed, 1 no startofpacket, 2 no endofpacket
        ("bit [31:0]", "out_data", "rsp", "q"),    # beats seen on aso_*
        ("bit [1:0]", "out_empty", "rsp"),
        ("bit [1:0]", "out_err", "rsp"),
        ("bit [1:0]", "out_ch", "rsp"),
        ("bit [1:0]", "outcome", "rsp"),
        ("bit", "out_framing_ok", "rsp"),          # SOP on the first beat only, empty / error on the last only, one channel
        ("bit [4:0]", "nbeats", "info", "rand"),
        ("bit [1:0]", "gap", "info", "rand"),       # idle clocks between beats
        ("bit [31:0]", "seed", "info", "rand"),
        ("bit", "need", "info"),                    # monitor: output packet still expected
    ],
    constraints="""
constraint c_len { nbeats dist { 1 := 3, [2:15] :/ 10, 16 := 2, [17:20] :/ 2 }; gap dist { 0 := 3, [1:3] :/ 1 }; }
constraint c_ch  { channel dist { [0:2] :/ 12, 3 := 1 }; }
constraint c_err { perr dist { 0 := 6, [1:3] :/ 2 }; err_beat < nbeats; }
constraint c_mal { mal dist { 0 := 12, 1 := 1 }; }
""",
    tr_functions="""
function void post_randomize();
  bit [31:0] x = seed | 32'h1;
  data.delete();
  for (int i = 0; i < nbeats; i++) begin x ^= x << 13; x ^= x >> 17; x ^= x << 5; data.push_back(x); end
  if (perr == 0) err_beat = 0;
  if (mal == 2) empty = 0;
endfunction
""",
    drv_rsp=False,
    drv_desc="one packet per item at readyLatency 1 (a beat only in a clock after asi_ready was high); random aso_ready",
    drv_bg="""
forever begin
  @(vif.drv_cb);
  vif.drv_cb.aso_ready <= ($urandom_range(99) < cfg.aso_ready_pct);
end""",
    drv_idle="""
vif.drv_cb.asi_valid <= 1'b0; vif.drv_cb.asi_data <= '0; vif.drv_cb.asi_startofpacket <= 1'b0;
vif.drv_cb.asi_endofpacket <= 1'b0; vif.drv_cb.asi_empty <= '0; vif.drv_cb.asi_channel <= '0;
vif.drv_cb.asi_error <= '0; vif.drv_cb.aso_ready <= 1'b1;
""",
    drv_item="""
int unsigned i = 0, to = 0, g = 0;
while (i < t.data.size() && to < cfg.timeout_cycles) begin
  @(vif.drv_cb); to++;
  // the sampled asi_ready is the one of the clock just ended: it allows a beat in the next clock
  if (vif.drv_cb.asi_ready === 1'b1 && g == 0) begin
    vif.drv_cb.asi_valid <= 1'b1;
    vif.drv_cb.asi_data  <= t.data[i];
    vif.drv_cb.asi_startofpacket <= (i == 0) && t.mal != 1;
    vif.drv_cb.asi_endofpacket   <= (i == t.data.size() - 1) && t.mal != 2;
    vif.drv_cb.asi_empty   <= (i == t.data.size() - 1) ? t.empty : 2'd0;
    vif.drv_cb.asi_channel <= t.channel;
    vif.drv_cb.asi_error   <= (i == t.err_beat) ? t.perr : 2'd0;
    i++; to = 0; g = t.gap;
  end else begin
    vif.drv_cb.asi_valid <= 1'b0;
    if (g != 0) g--;
  end
end
if (i < t.data.size()) `uvm_error("TIMEOUT", "Avalon-ST: asi_ready not seen")
@(vif.drv_cb);
vif.drv_cb.asi_valid <= 1'b0; vif.drv_cb.asi_startofpacket <= 1'b0; vif.drv_cb.asi_endofpacket <= 1'b0;
vif.drv_cb.asi_empty <= 2'd0; vif.drv_cb.asi_error <= 2'd0;
""",
    mon_desc="input packets rebuilt with the packet rules (readyLatency 1), paired in order with output packets",
    mon_members="""avalon_st_transaction in_q[$], cur_in, cur_out;
bit rdy_prev = 0;""",
    mon_tasks="""
function void drain();
  while (in_q.size() != 0 && !in_q[0].need && in_q[0] != cur_in) publish(in_q.pop_front());
endfunction""",
    mon_run="""
forever begin
  @(vif.mon_cb);
  if (vif.mon_cb.rst_n !== 1'b1) begin in_q.delete(); cur_in = null; cur_out = null; rdy_prev = 0; continue; end
  // output side first: a packet is output only after its endofpacket was taken
  if (vif.mon_cb.aso_valid && vif.mon_cb.aso_ready) begin
    if (cur_out == null) begin
      if (in_q.size() == 0 || !in_q[0].need || in_q[0] == cur_in) begin
        `uvm_error("MON", "Avalon-ST output beat with no complete input packet pending")
      end else begin
        cur_out = in_q[0];
        cur_out.out_framing_ok = vif.mon_cb.aso_startofpacket;
        cur_out.out_ch = vif.mon_cb.aso_channel;
      end
    end else if (vif.mon_cb.aso_startofpacket || vif.mon_cb.aso_channel != cur_out.out_ch) cur_out.out_framing_ok = 0;
    if (cur_out != null) begin
      cur_out.out_data.push_back(vif.mon_cb.aso_data);
      if (vif.mon_cb.aso_endofpacket) begin
        cur_out.out_empty = vif.mon_cb.aso_empty; cur_out.out_err = vif.mon_cb.aso_error;
        cur_out.need = 0; cur_out = null; drain();
      end else if (vif.mon_cb.aso_empty != 0 || vif.mon_cb.aso_error != 0) cur_out.out_framing_ok = 0;
    end
  end
  // input side: readyLatency 1
  if (vif.mon_cb.asi_valid && rdy_prev) begin
    if (vif.mon_cb.asi_startofpacket) begin
      if (cur_in != null) begin cur_in.outcome = AST_ABORT; cur_in.mal = 2; cur_in.need = 0; cur_in = null; drain(); end
      cur_in = avalon_st_transaction::type_id::create("t");
      cur_in.channel = vif.mon_cb.asi_channel; cur_in.outcome = AST_OUT; cur_in.out_framing_ok = 1;
      in_q.push_back(cur_in);
    end else if (cur_in == null) begin
      // beats outside a packet: the item of a packet sent without startofpacket
      cur_in = avalon_st_transaction::type_id::create("t");
      cur_in.channel = vif.mon_cb.asi_channel; cur_in.mal = 1; cur_in.outcome = AST_DROP; cur_in.out_framing_ok = 1;
      in_q.push_back(cur_in);
    end
    if (vif.mon_cb.asi_error != 0 && cur_in.perr == 0) begin
      cur_in.perr = vif.mon_cb.asi_error; cur_in.err_beat = 5'(cur_in.data.size());
    end
    cur_in.data.push_back(vif.mon_cb.asi_data);
    if (vif.mon_cb.asi_endofpacket) begin
      cur_in.empty = vif.mon_cb.asi_empty;
      if (cur_in.outcome == AST_OUT && cur_in.channel > cfg.max_channel) cur_in.outcome = AST_DROP;
      cur_in.need = (cur_in.outcome == AST_OUT);
      cur_in = null;
      drain();
    end
  end
  rdy_prev = vif.mon_cb.asi_ready;
end
""",
    predict="""
begin
  int unsigned n = t.data.size();
  t.out_data.delete(); t.out_empty = 0; t.out_err = 0; t.out_ch = 0; t.out_framing_ok = 1;
  if (t.mal == 1 || (t.mal == 0 && t.channel > 2)) t.outcome = AST_DROP;
  else if (t.mal == 2) t.outcome = AST_ABORT;
  else begin
    t.outcome = AST_OUT;
    for (int unsigned i = 0; i < n && i < AST_MAX_BEATS; i++) t.out_data.push_back(t.data[i]);
    t.out_empty = (n > AST_MAX_BEATS) ? 2'd0 : t.empty;
    t.out_err = t.perr | ((n > AST_MAX_BEATS) ? 2'b10 : 2'b00);
    t.out_ch = t.channel;
  end
end
""",
    checks="""
if (t.data.size() == 0) fail(t, "empty packet");
if (t.outcome == AST_OUT && t.data.size() > AST_MAX_BEATS && !t.out_err[1]) fail(t, "truncated packet without error[1]");
""",
    coverage="""
cp_len     : coverpoint t_len() { bins single = {1}; bins short_ = {[2:4]}; bins mid = {[5:15]}; bins max = {16}; bins over = {[17:32]}; }
cp_ch      : coverpoint tr.channel { bins ch[] = {[0:2]}; bins above_max = {3}; }
cp_empty   : coverpoint tr.empty iff (tr.outcome == AST_OUT) { bins e[] = {[0:3]}; }
cp_err     : coverpoint tr.perr { bins none = {0}; bins crc = {1}; bins ovf = {2}; bins both = {3}; }
cp_outcome : coverpoint tr.outcome { bins out = {AST_OUT}; bins drop = {AST_DROP}; bins abort = {AST_ABORT}; }
cp_errpos  : coverpoint (tr.err_beat == tr.data.size() - 1) iff (tr.perr != 0 && tr.data.size() > 1) { bins on_eop = {1}; bins early = {0}; }
""",
    cov_functions="",
    directed="""
t = item(); t.seed = 32'h1; t.channel = 0; t.empty = 2; t.fill_n(1); send(t);            // single beat (SOP + EOP)
t = item(); t.seed = 32'h2; t.channel = 1; t.empty = 3; t.perr = 1; t.err_beat = 2; t.fill_n(5); send(t);
t = item(); t.seed = 32'h3; t.channel = 2; t.empty = 1; t.perr = 2; t.err_beat = 0; t.gap = 2; t.fill_n(8); send(t);
t = item(); t.seed = 32'h4; t.channel = 0; t.empty = 0; t.fill_n(16); send(t);           // maximum
t = item(); t.seed = 32'h5; t.channel = 1; t.empty = 2; t.perr = 1; t.err_beat = 18; t.fill_n(20); send(t);  // truncated
t = item(); t.seed = 32'h6; t.channel = 3; t.fill_n(3); send(t);                          // above maxChannel
t = item(); t.seed = 32'h7; t.channel = 0; t.mal = 1; t.fill_n(2); send(t);               // no startofpacket
t = item(); t.seed = 32'h8; t.channel = 1; t.mal = 2; t.perr = 3; t.err_beat = 1; t.fill_n(4); send(t);  // no endofpacket
t = item(); t.seed = 32'h9; t.channel = 2; t.empty = 1; t.fill_n(2); send(t);             // aborts the previous one
for (int i = 0; i < 4; i++) begin t = item(); t.seed = 100 + i; t.channel = i % 3; t.empty = i; t.fill_n(1 + i); send(t); end
for (int e = 0; e < 4; e++) begin t = item(); t.seed = 200 + e; t.channel = 0; t.empty = e; t.fill_n(3); send(t); end
""",
    drain_ns=4000,
    model=MODEL,
    sva=SVA,
    smoke=SMOKE,
)
SPEC["tr_functions"] += """
function void fill_n(int unsigned n);
  bit [31:0] x = seed | 32'h1;
  data.delete();
  for (int unsigned i = 0; i < n; i++) begin x ^= x << 13; x ^= x >> 17; x ^= x << 5; data.push_back(x); end
endfunction
"""
SPEC["coverage"] = SPEC["coverage"].replace("t_len()", "tr.data.size()")
del SPEC["cov_functions"]
