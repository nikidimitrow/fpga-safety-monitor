// SPDX-License-Identifier: Apache-2.0
//
// Properties of power_bench. Included inside the module by bench.sby.
//
// The one assumption is a reset at the start. Commands and their numbers, the rail, the
// frames and any later reset are free in every cycle.
//
// Layout: an observer who sees the pins and nothing else, and counts clock cycles where the
// design counts microseconds; then the rules B1..B8 in his words; then invariants that let
// induction close.

  reg f_started = 1'b0;
  always @(posedge clk_i) f_started <= 1'b1;
  always @* if (!f_started) assume (!rst_ni);

  // ==========================================================================
  // The observer
  // ==========================================================================

  // A command is new when its number is not that of the last one.
  reg         f_any = 1'b0;
  reg  [15:0] f_number = '0;
  wire        f_new = cmd_valid_i && (!f_any || cmd_seq_i != f_number);
  wire        f_cmd_on  = f_new && cmd_i[31:28] == 4'd1;
  wire        f_cmd_off = f_new && cmd_i[31:28] == 4'd2;
  wire        f_cmd_cut = f_new && cmd_i[31:28] == 4'd3;
  wire        f_cmd_dip = f_new && cmd_i[31:28] == 4'd4;

  // Cycles in a row, not counting the present one
  reg  [31:0] f_on_for = '0, f_off_for = '0;    // supply on, supply off
  reg  [31:0] f_down_for = '0;                  // supply off and rail down
  reg  [1:0]  f_rail = 2'b11;                   // the rail, two clock edges late

  // What has been asked for
  reg         f_asked = 1'b0;                   // to switch on
  reg         f_set = 1'b0;                     // to switch off at a certain time
  reg  [27:0] f_at = '0;
  reg  [27:0] f_length = '0;                    // of the next dip, or of the present one
  wire [31:0] f_at_cycles = f_at * US_CYCLES, f_dip_cycles = f_length * US_CYCLES;

  // What that means for the next cycle
  reg         f_dipping = 1'b0;                 // the supply is off for a dip
  wire [32:0] f_age   = (power_o ? f_on_for : f_off_for) + 33'd1;    // with the present cycle
  wire        f_due   = power_o && f_set && f_age >= f_at_cycles;
  wire        f_enter = f_due && f_length != '0 && !f_cmd_off;
  wire        f_leave = f_dipping && f_age == f_dip_cycles && !f_cmd_off;

  // The books
  reg         f_ran = 1'b0;                     // supply on and rail up since the last cut
  reg  [31:0] f_cuts = '0, f_dips = '0;
  wire        f_count = f_ran && !power_o && !f_dipping && f_down_for >= OFF_CYCLES;

  // One cycle ago
  reg         f_was_on = 1'b0, f_was_due = 1'b0, f_was_cmd_off = 1'b0, f_was_leave = 1'b0;
  reg         f_was_down = 1'b0;                // the rail was down for long enough
  reg         f_was_asked = 1'b0;               // the same, and somebody wants the supply on
  reg         f_was_cmd_cut = 1'b0;

  function automatic [31:0] f_more(input [31:0] n);
    f_more = (n == '1) ? n : n + 1'b1;
  endfunction

  always @(posedge clk_i) begin
    if (!rst_ni) begin
      {f_any, f_number, f_on_for, f_off_for, f_down_for} <= '0;
      {f_asked, f_set, f_at, f_length, f_dipping}        <= '0;
      {f_ran, f_cuts, f_dips}                            <= '0;
      {f_was_on, f_was_due, f_was_cmd_off, f_was_leave}  <= '0;
      {f_was_down, f_was_asked, f_was_cmd_cut}           <= '0;
      f_rail <= 2'b11;
    end else begin
      if (f_new) {f_any, f_number} <= {1'b1, cmd_seq_i};
      f_rail     <= {f_rail[0], rail_i};
      f_on_for   <= power_o ? f_more(f_on_for) : '0;
      f_off_for  <= power_o ? '0 : f_more(f_off_for);
      f_down_for <= (power_o || f_rail[1]) ? '0 : f_more(f_down_for);

      if (f_cmd_off || power_o)                     f_asked <= 1'b0;
      else if (f_cmd_on && !f_dipping)              f_asked <= 1'b1;

      if (f_cmd_cut)                                {f_set, f_at} <= {1'b1, cmd_i[27:0]};
      else if (f_cmd_off || f_due)                  f_set <= 1'b0;

      if (f_cmd_off || f_leave)                     f_length <= '0;
      else if (f_cmd_dip && !f_dipping && !f_enter) f_length <= cmd_i[27:0];

      f_dipping <= f_enter || (f_dipping && !f_leave && !f_cmd_off);

      f_ran <= (power_o && f_rail[1]) || (f_ran && !f_count);
      if (f_count) f_cuts <= f_cuts + 1'b1;
      if (f_leave) f_dips <= f_dips + 1'b1;

      f_was_on      <= power_o;
      f_was_due     <= f_due;
      f_was_cmd_off <= f_cmd_off;
      f_was_cmd_cut <= f_cmd_cut;
      f_was_leave   <= f_leave;
      f_was_down    <= (f_down_for >= OFF_CYCLES);
      f_was_asked   <= f_asked && !power_o && f_down_for > OFF_CYCLES && !f_cmd_off;
    end
  end

  // ==========================================================================
  // The rules
  // ==========================================================================

  wire f_rise = power_o && !f_was_on;
  wire f_fall = !power_o && f_was_on;

  always @(posedge clk_i) if (f_started && rst_ni) begin
    // B1  The supply comes on after a new ON command, or at the end of a dip.
    if (f_rise) B1_asked: assert (f_asked || f_was_leave);

    // B2  Except after a dip it comes on only when it was off and the rail was down for
    //     OFF_US without a break.
    if (f_rise && !f_was_leave) B2_down: assert (f_was_down);

    // B3  It goes off after a new OFF command, or when the set time is reached. That is
    //     exactly so many microseconds after it came on, or at once if they have passed.
    if (f_fall) B3_reason: assert (f_was_cmd_off || f_was_due);
    if (f_was_cmd_off || f_was_due) B3_off: assert (!power_o);

    // B4  A dip lasts exactly as long as set, unless an OFF command makes it a cut.
    if (f_was_leave) B4_back: assert (power_o);
    if (f_dipping)   B4_away: assert (!power_o && f_off_for < f_dip_cycles);

    // B5  The books know how often the supply was on with the rail up, then off with the
    //     rail down for OFF_US; and how many dips came to their end.
    B5_cuts: assert (cuts_o == f_cuts);
    B5_dips: assert (dips_o == f_dips);

    // B6  Nothing else holds the supply back.
    if (f_was_asked) B6_on: assert (power_o);

    // B7  The time that goes into the books for a cut is the true one, in whole microseconds.
    if (f_fall && f_on_for < FOREVER * US_CYCLES)
      B7_time: assert (cut_o * US_CYCLES <= f_on_for && f_on_for < (cut_o + 1) * US_CYCLES);

    // B8  The report names the last new command, and what it says about the pins is true.
    if (f_any) B8_ack: assert (ack_o == f_number);
    B8_pins: assert (rail_o == f_rail[1] && (state_o == UP) == power_o && armed_o == f_set);
  end

  // The good paths exist.
  always @(posedge clk_i) if (f_started && rst_ni) begin
    C1_cut:  cover (cuts_o == 2 && state_o == OFF);
    C2_dip:  cover (dips_o == 1 && cuts_o == 1 && !power_o && f_rail == '0);
    C3_long: cover (f_fall && f_was_due && f_on_for == 6 * US_CYCLES);
  end

`ifdef FORMAL_INVARIANTS
  // ==========================================================================
  // How the design and the observer belong together
  // ==========================================================================
  always @(posedge clk_i) if (f_started && rst_ni) begin
    I_pre:    assert (pre_q < US_CYCLES);
    I_number: assert (first_q == !f_any);
    I_state:  assert ((state_o == DIP) == f_dipping);
    I_asked:  assert (on_q == (f_asked && !power_o) && !(f_asked && f_dipping));
    I_length: assert (dip_q == f_length);
    I_at:     assert (!f_set || cut_at_q == f_at);
    I_ran:    assert (ran_q == f_ran && !(state_o == OFF && f_ran));
    I_low:    assert (low_q == (f_down_for > OFF_CYCLES ? OFF_CYCLES : f_down_for));
    I_was:    assert (f_was_on == (f_on_for != '0));
    I_wait:   assert (!(state_o == FALLING && f_asked) || f_down_for <= OFF_CYCLES);
    if (power_o || f_dipping) begin
      if (time_o != FOREVER) I_time: assert (f_age == time_o * US_CYCLES + pre_q);
      else                   I_late: assert (f_age >= FOREVER * US_CYCLES);
    end
  end
`endif
