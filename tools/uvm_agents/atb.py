# ATB trace source (AMBA 4 ATB Protocol Specification): ATVALID / ATREADY data
# beats with ATID and ATBYTES on a 32-bit ATDATA, the AFVALID / AFREADY flush
# handshake started by the sink, SYNCREQ, and the ATWAKEUP wake-up signal.
#
# tb/top_tb.sv atb_model (trace sink, e.g. the input port of a trace buffer):
#   * ATREADY only while the sink is awake (ATWAKEUP seen high the clock
#     before), an LFSR adds wait states, and ATREADY drops while the 16-entry
#     byte FIFO has room for fewer than five entries (four bytes + a marker).
#   * each accepted beat pushes ATBYTES + 1 bytes, lane 0 first, tagged with
#     ATID. ATID 0x00 (null) and 0x70-0x7F (reserved) are dropped.
#   * the FIFO drains one entry per clock (an LFSR stalls it sometimes) onto a
#     byte-wide trace port tp_valid / tp_id / tp_data.
#   * after every 10 accepted beats the sink raises AFVALID and holds it until
#     AFREADY. On the handshake it puts a flush marker in the FIFO behind every
#     byte accepted up to and including that clock; tp_flush pulses when the
#     marker leaves, so all data from before the flush has been output first.
#   * SYNCREQ pulses for one clock after every 32nd accepted beat.
from _lib import wait_cb

MODEL = """
module atb_model (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        atvalid,
  input  logic [6:0]  atid,
  input  logic [1:0]  atbytes,
  input  logic [31:0] atdata,
  input  logic        afready,
  input  logic        atwakeup,
  output logic        atready,
  output logic        afvalid,
  output logic        syncreq,
  output logic        tp_valid,
  output logic [6:0]  tp_id,
  output logic [7:0]  tp_data,
  output logic        tp_flush
);
  logic        f_mk [0:15];
  logic [6:0]  f_id [0:15];
  logic [7:0]  f_d  [0:15];
  logic [3:0]  wp, rp, p;
  logic [4:0]  cnt, npush;
  logic [7:0]  lfsr;
  logic [3:0]  fcnt;            // beats since the last flush request
  logic [4:0]  scnt;            // beats since the last SYNCREQ
  logic        awake, acc, keep, fl, pop;

  assign keep    = (atid != 7'h00) && (atid[6:4] != 3'b111);
  assign atready = rst_n && awake && !(lfsr[1:0] == 2'b00) && (cnt <= 5'd11);
  assign acc     = atvalid && atready;
  assign fl      = afvalid && afready;
  assign pop     = (cnt != 5'd0) && !(lfsr[4] && lfsr[6] && lfsr[7]);

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < 16; i++) begin f_mk[i] <= 1'b0; f_id[i] <= 7'h0; f_d[i] <= 8'h0; end
      wp <= 4'd0; rp <= 4'd0; cnt <= 5'd0; lfsr <= 8'h3D; fcnt <= 4'd0; scnt <= 5'd0; awake <= 1'b0;
      afvalid <= 1'b0; syncreq <= 1'b0; tp_valid <= 1'b0; tp_id <= 7'h0; tp_data <= 8'h0; tp_flush <= 1'b0;
    end else begin
      lfsr  <= {lfsr[6:0], lfsr[7] ^ lfsr[5] ^ lfsr[4] ^ lfsr[3]};
      awake <= atwakeup;
      // ---- trace port: one FIFO entry per clock
      tp_valid <= 1'b0; tp_flush <= 1'b0;
      if (pop) begin
        if (f_mk[rp]) tp_flush <= 1'b1;
        else begin tp_valid <= 1'b1; tp_id <= f_id[rp]; tp_data <= f_d[rp]; end
        rp <= rp + 4'd1;
      end
      // ---- accepted beat: its bytes, then a flush marker of the same clock
      npush = 5'd0;
      if (acc && keep)
        for (int b = 0; b < 4; b++)
          if (b <= atbytes) begin
            p = wp + npush[3:0];
            f_mk[p] <= 1'b0; f_id[p] <= atid; f_d[p] <= atdata[8 * b +: 8];
            npush = npush + 5'd1;
          end
      if (fl) begin
        p = wp + npush[3:0];
        f_mk[p] <= 1'b1; f_id[p] <= 7'h0; f_d[p] <= 8'h0;
        npush = npush + 5'd1;
      end
      wp  <= wp + npush[3:0];
      cnt <= cnt + npush - {4'b0, pop};
      // ---- flush request every 10 beats, held until AFREADY
      if (fl) afvalid <= 1'b0;
      if (acc) begin
        if (fcnt == 4'd9) begin fcnt <= 4'd0; afvalid <= 1'b1; end
        else fcnt <= fcnt + 4'd1;
      end
      // ---- SYNCREQ after every 32nd beat
      syncreq <= 1'b0;
      if (acc) begin
        scnt <= scnt + 5'd1;
        if (scnt == 5'd31) syncreq <= 1'b1;
      end
    end
  end
endmodule
"""

SVA = """
// no X on the sink's outputs out of reset
assert property (@(posedge clk) disable iff (!rst_n) !$isunknown({atready, afvalid, syncreq, tp_valid, tp_flush}))
  else $error("ATB: X on ATREADY / AFVALID / SYNCREQ / trace port");
assert property (@(posedge clk) disable iff (!rst_n) atvalid |-> !$isunknown({atid, atbytes, atdata}))
  else $error("ATB: X on ATID / ATBYTES / ATDATA with ATVALID");
// source rules
assert property (@(posedge clk) disable iff (!rst_n) atvalid && !atready |=> atvalid && $stable({atid, atbytes, atdata}))
  else $error("ATB: beat changed or dropped before ATREADY");
assert property (@(posedge clk) disable iff (!rst_n) atvalid |-> atwakeup)
  else $error("ATB: ATVALID without ATWAKEUP");
assert property (@(posedge clk) disable iff (!rst_n) afready |-> afvalid)
  else $error("ATB: AFREADY without a flush request");
// sink rules
assert property (@(posedge clk) disable iff (!rst_n) afvalid && !afready |=> afvalid)
  else $error("ATB: AFVALID dropped before AFREADY");
assert property (@(posedge clk) disable iff (!rst_n) syncreq |=> !syncreq)
  else $error("ATB: SYNCREQ longer than one clock");
assert property (@(posedge clk) disable iff (!rst_n) tp_valid |-> tp_id != 7'h00 && tp_id[6:4] != 3'b111)
  else $error("ATB: null or reserved ATID on the trace port");
assert property (@(posedge clk) disable iff (!rst_n) !(tp_valid && tp_flush))
  else $error("ATB: trace byte and flush marker in the same clock");
cover property (@(posedge clk) disable iff (!rst_n) afvalid && !afready ##1 afvalid && afready);
cover property (@(posedge clk) disable iff (!rst_n) atvalid && atready && atid[6:4] == 3'b111);
cover property (@(posedge clk) disable iff (!rst_n) atvalid && !atready ##1 atvalid && atready && atbytes == 2'd3);
cover property (@(posedge clk) disable iff (!rst_n) syncreq);
cover property (@(posedge clk) disable iff (!rst_n) $rose(atwakeup) ##[1:3] atvalid && atready);
"""

SMOKE = """
int checks = 0;
int fails  = 0;

logic clk = 1'b0;
logic rst_n = 1'b0;
logic        atvalid = 0, afready = 0, atwakeup = 0;
logic [6:0]  atid = 0;
logic [1:0]  atbytes = 0;
logic [31:0] atdata = 0;
wire         atready, afvalid, syncreq, tp_valid, tp_flush;
wire  [6:0]  tp_id;
wire  [7:0]  tp_data;

always #5 clk = ~clk;

atb_model u_dut (.clk(clk), .rst_n(rst_n), .atvalid(atvalid), .atid(atid), .atbytes(atbytes), .atdata(atdata),
                 .afready(afready), .atwakeup(atwakeup), .atready(atready), .afvalid(afvalid), .syncreq(syncreq),
                 .tp_valid(tp_valid), .tp_id(tp_id), .tp_data(tp_data), .tp_flush(tp_flush));

task automatic chk(input bit ok, input string msg);
  checks++;
  if (!ok) begin fails++; $display("  [FAIL] %s", msg); end
endtask

// trace-port log (a marker is logged with o_mk = 1), filled at every posedge
logic        o_mk [0:1023];
logic [6:0]  o_id [0:1023];
logic [7:0]  o_d  [0:1023];
int no = 0, nacc = 0, nwait = 0, nsync = 0, sync_at = -1, sync_len_bad = 0, nfv = 0;
logic sync_prev = 0;
always @(posedge clk) begin
  if (tp_valid || tp_flush) begin o_mk[no % 1024] = tp_flush; o_id[no % 1024] = tp_id; o_d[no % 1024] = tp_data; no++; end
  if (syncreq) begin nsync++; sync_at = nacc; end
  if (atvalid && atready) nacc++;
  if (atvalid && !atready) nwait++;
  if (syncreq && sync_prev) sync_len_bad++;
  sync_prev = syncreq;
end

task automatic idle(input int n); repeat (n) @(negedge clk); endtask
task automatic beat(input logic [6:0] id, input logic [1:0] nb, input logic [31:0] d);
  bit acc;
  atvalid = 1; atid = id; atbytes = nb; atdata = d;
  do begin @(posedge clk); acc = atready; @(negedge clk); end while (!acc);
  atvalid = 0;
endtask
// drain: wait until the trace port has been quiet for a while
task automatic drain();
  int q = 0;
  while (q < 12) begin @(negedge clk); if (tp_valid || tp_flush) q = 0; else q++; end
endtask
int o0;
// the k-th trace record since o0 is a byte of id with data d
function automatic bit rec(input int k, input logic [6:0] id, input logic [7:0] d);
  rec = !o_mk[(o0 + k) % 1024] && o_id[(o0 + k) % 1024] == id && o_d[(o0 + k) % 1024] == d;
endfunction

initial begin
  idle(3);
  chk(!atready && !afvalid && !syncreq && !tp_valid && !tp_flush, "idle in reset");
  @(negedge clk); rst_n = 1; #1;
  chk(!atready, "asleep right after reset");
  idle(3);
  // ---- wake-up: no ATREADY until ATWAKEUP has been seen
  chk(!atready, "asleep: ATREADY low");
  atwakeup = 1; #1;
  chk(!atready, "ATREADY not in the clock ATWAKEUP rises");
  idle(3);
  chk(atready, "awake: ATREADY high");

  // ---- ATBYTES: lane 0 first, one byte per lane
  o0 = no;
  beat(7'h10, 2'd0, 32'hAABB_CC11);
  beat(7'h10, 2'd1, 32'hAABB_2221);
  beat(7'h11, 2'd2, 32'hAA33_3231);
  beat(7'h12, 2'd3, 32'h4443_4241);
  drain();
  chk(no == o0 + 10, $sformatf("1 + 2 + 3 + 4 bytes on the trace port (%0d)", no - o0));
  chk(rec(0, 7'h10, 8'h11) && rec(1, 7'h10, 8'h21) && rec(2, 7'h10, 8'h22), "ATBYTES 0 and 1");
  chk(rec(3, 7'h11, 8'h31) && rec(4, 7'h11, 8'h32) && rec(5, 7'h11, 8'h33), "ATBYTES 2: three lanes");
  chk(rec(6, 7'h12, 8'h41) && rec(7, 7'h12, 8'h42) && rec(8, 7'h12, 8'h43) && rec(9, 7'h12, 8'h44), "ATBYTES 3: four lanes");
  // ---- null and reserved IDs are dropped, the highest valid ID is kept
  o0 = no;
  beat(7'h00, 2'd3, 32'hFFFF_FFFF);
  beat(7'h70, 2'd0, 32'h55);
  beat(7'h7D, 2'd1, 32'h66);
  beat(7'h7F, 2'd3, 32'h77);
  beat(7'h6F, 2'd0, 32'h6F);
  beat(7'h01, 2'd0, 32'h01);
  drain();
  chk(no == o0 + 2 && rec(0, 7'h6F, 8'h6F) && rec(1, 7'h01, 8'h01), "IDs 0x00 and 0x70-0x7F dropped, 0x01 / 0x6F kept");
  chk(nacc == 10, "ten beats accepted");

  // ---- the 10th beat raised AFVALID; AFREADY puts a marker behind the data
  #1; chk(afvalid, "AFVALID after the 10th beat");
  idle(3);
  chk(afvalid, "AFVALID held until AFREADY");
  o0 = no;
  beat(7'h20, 2'd3, 32'h2423_2221);
  // AFREADY in the clock that accepts the next beat: that beat is before the marker
  atvalid = 1; atid = 7'h21; atbytes = 2'd1; atdata = 32'h0000_3231;
  #1; while (!atready) begin @(negedge clk); #1; end
  afready = 1;
  @(negedge clk); atvalid = 0; afready = 0;
  #1; chk(!afvalid, "AFVALID dropped after the handshake");
  beat(7'h22, 2'd0, 32'h41);                  // after the flush: behind the marker
  drain();
  chk(no == o0 + 8 && o_mk[(o0 + 6) % 1024] && rec(5, 7'h21, 8'h32) && rec(7, 7'h22, 8'h41),
      "flush marker after every byte accepted up to AFREADY, before later bytes");
  // a flush with no data in flight: the marker comes out at once
  for (int i = 0; i < 7; i++) beat(7'h30, 2'd0, i);
  drain();
  #1; chk(afvalid, "AFVALID again after 10 more beats");
  o0 = no;
  afready = 1; @(negedge clk); afready = 0;
  drain();
  chk(no == o0 + 1 && o_mk[o0 % 1024], "a flush of an empty FIFO: just the marker");
  chk(nfv == 0 && sync_len_bad == 0 && nsync == 0, "no SYNCREQ yet");

  // ---- back-pressure: four-byte beats fill the FIFO faster than it drains
  begin : bp
    int w0 = nwait;
    o0 = no;
    for (int i = 0; i < 12; i++) beat(7'h40 + i[6:0], 2'd3, {4{8'(i)}});
    drain();
    chk(nwait - w0 >= 20, $sformatf("FIFO full: ATREADY wait states (%0d)", nwait - w0));
    begin
      bit ok = 1;
      for (int i = 0; i < 12; i++) for (int b = 0; b < 4; b++) if (!rec(4 * i + b, 7'h40 + i[6:0], 8'(i))) ok = 0;
      chk(ok && no == o0 + 48, "48 bytes in order, none lost");
    end
  end
  // ---- SYNCREQ after the 32nd beat, one clock long
  chk(nsync == 1 && sync_at == 32 && sync_len_bad == 0, $sformatf("SYNCREQ after beat 32 (at %0d, %0d)", sync_at, nsync));
  chk(afvalid, "flush request pending after beat 30");
  afready = 1; @(negedge clk); afready = 0; drain();
  // ---- sleep again: ATREADY drops with ATWAKEUP
  atwakeup = 0; idle(2);
  chk(!atready, "ATWAKEUP low: ATREADY low");
  atwakeup = 1; idle(2);
  o0 = no;
  for (int i = 0; i < 32; i++) beat(7'h05, 2'd0, i);
  drain();
  chk(nsync == 2 && sync_at == 64, "second SYNCREQ after beat 64");
  chk(nwait == 44, $sformatf("ATREADY wait states %0d", nwait));

  // ---- reset in the middle of a burst of data
  for (int i = 0; i < 4; i++) beat(7'h06, 2'd3, 32'hFFFF_FFFF);
  @(negedge clk); rst_n = 0; idle(2);
  chk(!tp_valid && !afvalid && !atready, "reset clears the trace port and the flush request");
  rst_n = 1; o0 = no; idle(3);
  chk(atready, "ATWAKEUP still high: awake again after reset");
  beat(7'h07, 2'd0, 32'h77); drain();
  chk(no == o0 + 1 && rec(0, 7'h07, 8'h77), "reset emptied the FIFO");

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
    vip="ATB-UVM-VIP", p="atb", P="ATB", dir="atb", family="Debug",
    desc="ARM AMBA 4 ATB trace source VIP: ATVALID / ATREADY beats with ATID and ATBYTES, the AFVALID / "
         "AFREADY flush handshake, SYNCREQ and ATWAKEUP, against a trace sink with a byte trace port.",
    about="""
The DUT model is a trace sink: it needs ATWAKEUP before it raises ATREADY, takes
ATBYTES + 1 bytes of each beat into a byte FIFO (dropping the null ATID 0x00 and
the reserved IDs 0x70-0x7F), back-pressures when the FIFO is nearly full and
drains it onto a byte-wide trace port. Every 10 beats it requests a flush; on
AFREADY it queues a flush marker behind every byte accepted so far. SYNCREQ
pulses after every 32nd beat. The driver is a trace source with ATWAKEUP
management that answers AFVALID with AFREADY as soon as its beat in flight is
out. The monitor pairs every trace-port byte with its beat, checks that the
flush marker comes after all data from before the flush, and reports SYNCREQ
with the beat count; the scoreboard predicts the bytes of every beat.""",
    timeout=300,
    ports=[
        ("in", "logic", "atvalid"), ("in", "logic [6:0]", "atid"), ("in", "logic [1:0]", "atbytes"),
        ("in", "logic [31:0]", "atdata"), ("in", "logic", "afready"), ("in", "logic", "atwakeup"),
        ("out", "logic", "atready"), ("out", "logic", "afvalid"), ("out", "logic", "syncreq"),
        ("out", "logic", "tp_valid"), ("out", "logic [6:0]", "tp_id"), ("out", "logic [7:0]", "tp_data"),
        ("out", "logic", "tp_flush"),
    ],
    defs="""
// items: a trace beat (driven), a completed flush and a SYNCREQ (both started by the sink)
localparam bit [1:0] ATB_BEAT = 2'd0, ATB_FLUSH = 2'd1, ATB_SYNC = 2'd2;
""",
    cfg="int unsigned sleep_gap = 4;   // the source drops ATWAKEUP for idle gaps of at least this many clocks",
    fields=[
        ("bit [1:0]", "kind", "req"),
        ("bit [6:0]", "id", "req"),
        ("bit [1:0]", "nbytes", "req"),        # ATBYTES
        ("bit [31:0]", "data", "req"),
        ("bit [31:0]", "obytes", "rsp"),       # trace-port bytes of this beat, k-th at [8k+7:8k]
        ("bit [2:0]", "onum", "rsp"),          # how many
        ("bit", "oid_ok", "rsp"),              # every byte carried the beat's ATID
        ("int unsigned", "pend", "rsp"),       # flush: beats from before AFREADY still not output at the marker
        ("int unsigned", "late", "rsp"),       # flush: bytes of later beats output before the marker
        ("bit [4:0]", "phase", "rsp"),         # SYNCREQ: beats accepted before it, modulo 32
        ("bit [3:0]", "gap", "info", "rand"),
        ("bit [2:0]", "idsel", "info", "rand"),
        ("bit", "woke", "info"),               # monitor: first beat after ATWAKEUP rose
        ("int unsigned", "fl_beats", "info"),  # monitor: beats accepted while the flush request was pending
        ("int unsigned", "need", "info"),      # monitor: trace bytes still expected
        ("longint unsigned", "cyc", "info"),   # monitor: clock of acceptance / of AFREADY
    ],
    constraints="""
constraint c_kind { kind == ATB_BEAT; }
constraint c_id   { idsel dist { 0 := 1, 1 := 1, [2:7] :/ 14 };
                    idsel == 0 -> id == 7'h00;
                    idsel == 1 -> id inside {[7'h70:7'h7F]};
                    idsel >= 2 -> id inside {[7'h01:7'h6F]}; }
constraint c_gap  { gap dist { 0 := 10, [1:3] :/ 3, [4:15] :/ 2 }; }
""",
    drv_rsp=False,
    drv_desc="one trace beat per item, ATWAKEUP raised a clock ahead and dropped in long idle gaps; "
             "a background thread answers AFVALID with a one-clock AFREADY once no beat is in flight",
    drv_members="""bit busy = 0, fl_req = 0, fl_done = 0;
bit awake = 0;   // ATWAKEUP as driven (an output clockvar cannot be read back)""",
    drv_bg="""
forever begin
  @(vif.drv_cb);
  vif.drv_cb.afready <= 1'b0;
  if (vif.drv_cb.afvalid !== 1'b1) fl_done = 0;
  else if (!fl_done) fl_req = 1;
  if (fl_req && !busy) begin vif.drv_cb.afready <= 1'b1; fl_req = 0; fl_done = 1; end
end""",
    drv_idle="""
vif.drv_cb.atvalid <= 1'b0; vif.drv_cb.atid <= '0; vif.drv_cb.atbytes <= '0; vif.drv_cb.atdata <= '0;
vif.drv_cb.afready <= 1'b0; vif.drv_cb.atwakeup <= 1'b0; awake = 0;
""",
    drv_item="""
// a pending flush is answered first: every earlier beat has been accepted
while (fl_req) @(vif.drv_cb);
if (t.gap != 0) begin
  if (t.gap >= cfg.sleep_gap) begin vif.drv_cb.atwakeup <= 1'b0; awake = 0; end
  repeat (t.gap) @(vif.drv_cb);
end
busy = 1;
if (!awake) begin vif.drv_cb.atwakeup <= 1'b1; awake = 1; @(vif.drv_cb); end
vif.drv_cb.atvalid <= 1'b1; vif.drv_cb.atid <= t.id; vif.drv_cb.atbytes <= t.nbytes; vif.drv_cb.atdata <= t.data;
""" + wait_cb("vif.drv_cb.atready === 1'b1", "ATB ATREADY") + """
vif.drv_cb.atvalid <= 1'b0;
busy = 0;
""",
    mon_desc="beats in acceptance order, completed by their trace-port bytes; flush completions (marker) and SYNCREQ",
    mon_members="""atb_transaction in_q[$], fl_q[$];   // beats waiting for bytes, flushes waiting for their marker
longint unsigned cyc = 0;
int unsigned nacc = 0;
bit wake_prev = 0, woke = 0;
atb_transaction fl_cur;               // flush request being answered""",
    mon_tasks="""
// publish the beats at the head that have all their bytes
function void drain();
  while (in_q.size() != 0 && in_q[0].need == 0) publish(in_q.pop_front());
endfunction""",
    mon_run="""
forever begin
  @(vif.mon_cb);
  cyc++;
  if (vif.mon_cb.rst_n !== 1'b1) begin in_q.delete(); fl_q.delete(); fl_cur = null; nacc = 0; continue; end
  // trace port first: it only carries bytes accepted in earlier clocks
  if (vif.mon_cb.tp_valid) begin
    if (in_q.size() == 0) `uvm_error("MON", "ATB trace byte with no beat outstanding")
    else begin
      atb_transaction o = in_q[0];
      o.obytes[8 * o.onum +: 8] = vif.mon_cb.tp_data;
      if (vif.mon_cb.tp_id != o.id) o.oid_ok = 0;
      o.onum++; o.need--;
      if (fl_q.size() != 0 && o.cyc > fl_q[0].cyc) fl_q[0].late++;
      drain();
    end
  end
  if (vif.mon_cb.tp_flush) begin
    if (fl_q.size() == 0) `uvm_error("MON", "ATB flush marker with no flush outstanding")
    else begin
      atb_transaction f = fl_q.pop_front();
      foreach (in_q[i]) if (in_q[i].cyc <= f.cyc && in_q[i].need != 0) f.pend++;
      publish(f);
    end
  end
  if (vif.mon_cb.syncreq) begin
    atb_transaction s = atb_transaction::type_id::create("t");
    s.kind = ATB_SYNC; s.phase = 5'(nacc % 32); s.oid_ok = 1;
    publish(s);
  end
  // flush handshake: beats of this clock count as before the flush
  if (vif.mon_cb.afvalid && fl_cur == null) begin
    fl_cur = atb_transaction::type_id::create("t");
    fl_cur.kind = ATB_FLUSH; fl_cur.oid_ok = 1;
  end
  if (vif.mon_cb.atwakeup && !wake_prev) woke = 1;
  wake_prev = vif.mon_cb.atwakeup;
  if (vif.mon_cb.atvalid && vif.mon_cb.atready) begin
    atb_transaction t = atb_transaction::type_id::create("t");
    t.kind = ATB_BEAT; t.id = vif.mon_cb.atid; t.nbytes = vif.mon_cb.atbytes; t.data = vif.mon_cb.atdata;
    t.oid_ok = 1; t.cyc = cyc; t.woke = woke; woke = 0;
    t.need = (t.id != 0 && t.id[6:4] != 3'b111) ? t.nbytes + 1 : 0;
    nacc++;
    if (fl_cur != null && !(vif.mon_cb.afvalid && vif.mon_cb.afready)) fl_cur.fl_beats++;
    in_q.push_back(t);
    drain();
  end
  if (vif.mon_cb.afvalid && vif.mon_cb.afready) begin
    fl_cur.cyc = cyc; fl_q.push_back(fl_cur); fl_cur = null;
  end
end
""",
    predict="""
t.oid_ok = 1;
if (t.kind == ATB_BEAT) begin
  bit keep = (t.id != 0 && t.id[6:4] != 3'b111);
  t.onum = keep ? t.nbytes + 1 : 0;
  t.obytes = 0;
  for (int b = 0; b < t.onum; b++) t.obytes[8 * b +: 8] = t.data[8 * b +: 8];
end else if (t.kind == ATB_FLUSH) begin
  t.pend = 0; t.late = 0;
end else t.phase = 0;
""",
    pair_skip="t.kind != ATB_BEAT",
    checks="""
if (t.kind == ATB_BEAT && t.id == 0) `uvm_info("CHK", "ATB null ATID 0x00 (dropped by the sink)", UVM_HIGH)
if (t.kind == ATB_FLUSH && t.fl_beats > 4) fail(t, $sformatf("source took %0d beats to answer AFVALID", t.fl_beats));
""",
    coverage="""
cp_kind   : coverpoint tr.kind { bins beat = {ATB_BEAT}; bins flush = {ATB_FLUSH}; bins sync = {ATB_SYNC}; }
cp_bytes  : coverpoint tr.nbytes iff (tr.kind == ATB_BEAT) { bins b1 = {0}; bins b2 = {1}; bins b3 = {2}; bins b4 = {3}; }
cp_id     : coverpoint tr.id iff (tr.kind == ATB_BEAT) { bins null_ = {7'h00}; bins low = {[7'h01:7'h0F]}; bins mid = {[7'h10:7'h5F]};
                                                        bins high = {[7'h60:7'h6F]}; bins rsvd = {[7'h70:7'h7F]}; }
cp_data   : coverpoint tr.data iff (tr.kind == ATB_BEAT) { bins zero = {0}; bins ones = {32'hFFFF_FFFF}; bins other = {[1:32'hFFFF_FFFE]}; }
cp_woke   : coverpoint tr.woke iff (tr.kind == ATB_BEAT) { bins after_sleep = {1}; bins awake = {0}; }
cp_flbeat : coverpoint tr.fl_beats iff (tr.kind == ATB_FLUSH) { bins none = {0}; bins some = {[1:$]}; }
""",
    directed="""
// every ATBYTES value, the null and reserved IDs, the ID range edges
for (int b = 0; b < 4; b++) begin t = item(); t.id = 7'h10 + b; t.nbytes = b; t.data = 32'h4433_2211 + b; send(t); end
t = item(); t.id = 7'h00; t.nbytes = 3; t.data = '1; send(t);
t = item(); t.id = 7'h70; t.nbytes = 0; t.data = 32'h70; send(t);
t = item(); t.id = 7'h7D; t.nbytes = 1; t.data = 32'h7D7D; send(t);
t = item(); t.id = 7'h7F; t.nbytes = 3; t.data = 32'h0; send(t);
t = item(); t.id = 7'h01; t.nbytes = 0; t.data = 32'h0; send(t);
t = item(); t.id = 7'h6F; t.nbytes = 3; t.data = '1; send(t);
// back-to-back four-byte beats: FIFO back-pressure, flush requests while data is in flight
for (int i = 0; i < 24; i++) begin t = item(); t.id = 7'h20 + (i % 3); t.nbytes = 3; t.data = {4{8'(i)}}; send(t); end
// long idle gaps: ATWAKEUP dropped and raised again
for (int i = 0; i < 4; i++) begin t = item(); t.id = 7'h30; t.nbytes = i; t.gap = 8 + i; t.data = 32'h1234_5678; send(t); end
// up to SYNCREQ and the next flush
for (int i = 0; i < 12; i++) begin t = item(); t.id = 7'h40; t.nbytes = i % 4; t.data = 32'hA5A5_0000 | i; send(t); end
""",
    drain_ns=3000,
    model=MODEL,
    sva=SVA,
    smoke=SMOKE,
)
