// SPDX-License-Identifier: Apache-2.0
//
// power_bench: switches the supply of a board under test and keeps the books about it.
//
//   OFF ------ ON command, and the rail is down ----------> UP
//   UP ------- OFF command, or the set time is reached ---> FALLING
//   FALLING -- rail down for OFF_US in a row -------------> OFF    counts a cut
//   UP ------- set time reached, and a dip length is set -> DIP
//   DIP ------ exactly that long -------------------------> UP     counts a dip
//
// A cut counts only if the 3.3 V of the board really came and really went, and the supply
// does not return before they went. A board that is fed through some other cable stops the
// test instead of faking it.

`default_nettype none

module power_bench #(
    parameter int unsigned US_CYCLES = 10,        // clock cycles in a microsecond, 2 or more
    parameter int unsigned OFF_US    = 500_000
) (
    input  wire         clk_i,
    input  wire         rst_ni,

    // Commands without errors. The same number again is the same command again: no effect.
    input  wire         cmd_valid_i,
    input  wire  [15:0] cmd_seq_i,
    input  wire  [31:0] cmd_i,                    // [31:28] what, [27:0] microseconds

    // The board under test
    input  wire         rail_i,                   // 1 = its 3.3 V are there; asynchronous
    input  wire         beat_i,                   // one cycle for every new frame from it
    output logic        power_o,
    output logic        reset_o,

    // The books. Times are microseconds since the supply was last switched, on or off.
    output logic [15:0] ack_o,                    // number of the last command
    output logic [1:0]  state_o,
    output wire         rail_o,
    output logic        armed_o,                  // a time to switch off is set
    output logic [31:0] cuts_o,
    output logic [31:0] dips_o,
    output logic [27:0] time_o,
    output logic [27:0] rail_up_o,                // from on to the rail up
    output logic [27:0] rail_down_o,              // from off to the rail down, 0 = still up
    output logic [27:0] cut_o,                    // how long the supply was on, the last time
    output logic [27:0] alive_o,                  // from on to the first frame
    output logic [31:0] frames_o,                 // since on
    output logic [27:0] gap_o                     // longest silence since the first frame
);

  localparam logic [1:0] FALLING = 2'd0, OFF = 2'd1, UP = 2'd2, DIP = 2'd3;
  localparam logic [3:0] OP_ON = 4'd1, OP_OFF = 4'd2, OP_CUT_AT = 4'd3, OP_DIP_LENGTH = 4'd4,
                         OP_RESET = 4'd5;
  localparam logic [27:0] FOREVER = '1;           // where the times stop: 268 seconds

  logic        first_q;                           // no command yet
  wire         cmd = cmd_valid_i && (first_q || cmd_seq_i != ack_o);
  wire  [3:0]  op  = cmd_i[31:28];
  wire  [27:0] arg = cmd_i[27:0];

  logic [1:0] rail_q;
  assign rail_o = rail_q[1];
  always_ff @(posedge clk_i) rail_q <= rst_ni ? {rail_q[0], rail_i} : 2'b11;

  localparam int unsigned OFF_CYCLES = OFF_US * US_CYCLES;
  localparam int unsigned LowW = $clog2(OFF_CYCLES + 1);
  logic [LowW-1:0] low_q;                         // supply off and rail down, cycles in a row
  wire             down = (low_q == LowW'(OFF_CYCLES));

  localparam int unsigned PreW = $clog2(US_CYCLES);
  logic [PreW-1:0] pre_q;
  wire             tick = (pre_q == PreW'(US_CYCLES - 1));

  logic        on_q;                              // ON has come, the rail is not down yet
  logic        ran_q;                             // supply on and rail up since the last cut
  logic        follow_q;                          // the rail has not followed the supply yet
  logic [27:0] cut_at_q, dip_q, reset_q, silent_q;

  logic [1:0] next;
  always_comb begin
    next = state_o;
    case (state_o)
      FALLING: if (down)                          next = OFF;
      OFF:     if (on_q && down)                  next = UP;
      UP:      if (armed_o && time_o >= cut_at_q) next = (dip_q != '0) ? DIP : FALLING;
      DIP:     if (time_o == dip_q)               next = UP;
    endcase
    if (cmd && op == OP_OFF && (next == UP || next == DIP)) next = FALLING;
  end
  wire on_now  = (next == UP) && !power_o;
  wire off_now = (next != UP) && power_o;

  always_ff @(posedge clk_i) begin
    if (!rst_ni) begin
      state_o <= FALLING;
      power_o <= 1'b0;
      first_q <= 1'b1;
      {ack_o, armed_o, on_q, ran_q, follow_q, reset_o}        <= '0;
      {cuts_o, dips_o, frames_o}                              <= '0;
      {time_o, rail_up_o, rail_down_o, cut_o, alive_o, gap_o} <= '0;
      {cut_at_q, dip_q, reset_q, silent_q}                    <= '0;
      {low_q, pre_q}                                          <= '0;
    end else begin
      state_o <= next;
      power_o <= (next == UP);

      // The cycle of the switching already counts, so a cut that is set for T microseconds
      // comes exactly T * US_CYCLES cycles after the supply came on.
      if (on_now || off_now) begin
        time_o <= '0;
        pre_q  <= PreW'(1);
      end else begin
        if (tick && time_o != FOREVER) time_o <= time_o + 1'b1;
        pre_q <= tick ? '0 : pre_q + 1'b1;
      end

      if (power_o || rail_o) low_q <= '0;
      else if (!down)        low_q <= low_q + 1'b1;

      if (power_o && rail_o) ran_q <= 1'b1;
      if (state_o == FALLING && next == OFF) begin
        if (ran_q) cuts_o <= cuts_o + 1'b1;
        ran_q <= 1'b0;
      end
      if (state_o == DIP && next == UP) dips_o <= dips_o + 1'b1;

      if (off_now) begin
        cut_o       <= time_o;
        rail_down_o <= '0;
        follow_q    <= 1'b1;
      end else if (on_now) begin
        rail_up_o   <= '0;
        follow_q    <= 1'b1;
      end else if (follow_q && rail_o == power_o) begin
        follow_q    <= 1'b0;
        if (power_o) rail_up_o <= time_o;
        else         rail_down_o <= time_o;
      end

      if (on_now) begin
        {frames_o, alive_o, silent_q, gap_o} <= '0;
      end else if (power_o && beat_i) begin
        frames_o <= frames_o + 1'b1;
        silent_q <= '0;
        if (frames_o == '0) alive_o <= time_o;
      end else if (power_o && frames_o != '0) begin
        if (tick && silent_q != FOREVER) silent_q <= silent_q + 1'b1;
        if (silent_q > gap_o) gap_o <= silent_q;
      end

      reset_o <= (reset_q != '0);
      if (tick && reset_q != '0)        reset_q <= reset_q - 1'b1;
      if (on_now)                       on_q    <= 1'b0;
      if (off_now)                      armed_o <= 1'b0;
      if (state_o == DIP && next != DIP) dip_q  <= '0;

      if (cmd) begin
        first_q <= 1'b0;
        ack_o   <= cmd_seq_i;
        case (op)
          OP_ON:         if (state_o != DIP && !power_o && !on_now) on_q <= 1'b1;
          OP_OFF:        {on_q, armed_o, dip_q} <= '0;
          OP_CUT_AT:     {armed_o, cut_at_q} <= {1'b1, arg};
          OP_DIP_LENGTH: if (state_o != DIP && next != DIP) dip_q <= arg;
          OP_RESET:      reset_q <= arg;
          default:       ;
        endcase
      end
    end
  end

`ifdef FORMAL_BENCH
  `include "power_bench_props.svh"
`endif

endmodule

`default_nettype wire
