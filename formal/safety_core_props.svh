// SPDX-License-Identifier: Apache-2.0
//
// Properties of safety_core. Included inside the module by the core tasks of
// monitor.sby.
//
// The one assumption is that power-on reset is applied at the start. The bytes,
// the E-stop loop, the reset button and any later reset are free: the solver may
// pick any value for them in any cycle. (The zero task drops the assumption and
// starts from cleared registers instead.)
//
// Two words are borrowed from the submodules, each with its own proof:
//   frame_ok  the last ten bytes on the wire were a well-formed frame  (P0)
//   env_ok    the command satisfies the three speed limits             (E1)
//
// Layout: a reference model that is built from the pins and shares no logic with
// the design, then the safety properties (P1..P5, P9), then what a monitor must still
// do when nothing is wrong (P6..P8), then invariants that let induction close.

  reg [2:0] f_edges = '0;                       // clock edges seen so far, saturating
  always @(posedge clk_i) if (f_edges != '1) f_edges <= f_edges + 1'b1;
`ifndef FORMAL_NO_RESET
  always @* if (f_edges == 0) assume (!rst_ni);
`endif

  // ==========================================================================
  // Reference model
  // ==========================================================================

  // The operator's inputs, two clock edges late, as any synchroniser makes them.
  reg [1:0] f_loop = '0, f_btn = '0;
  always @(posedge clk_i) begin
    f_loop <= rst_ni ? {f_loop[0], estop_ni}   : 2'b00;
    f_btn  <= rst_ni ? {f_btn[0], reset_btn_i} : 2'b00;
  end
  wire f_closed  = f_loop[1];                   // E-stop loop
  wire f_pressed = f_btn[1];                    // reset button

  // Fresh: the counter is 1..MAX_GAP ahead of the last good frame that was taken.
  reg  [15:0] f_ref_seq  = '0;
  reg         f_have_ref = 1'b0;
  wire [15:0] f_step     = f_seq - f_ref_seq;
  wire        f_fresh    = frame_ok && f_have_ref && f_step >= 16'd1 && f_step <= MAX_GAP;
  wire        f_still    = (f_v == 0) && (f_w == 0);

  // Waiting: the monitor is armed and the start has not come yet.
  reg  [31:0] f_waited   = '0;                  // cycles since it was armed
  wire        f_expires  = (state_o == READY) && (f_waited == WAIT_CYCLES - 1);
  always @(posedge clk_i) f_waited <= (rst_ni && state_o == READY) ? f_waited + 1'b1 : '0;

  // Sign of life: the only event that may start the machine or keep it running.
  reg  [31:0] f_age      = '1;                  // cycles since the last one
  wire        f_time_up  = (f_age >= WDT_CYCLES - 1);
  wire        f_life     = rst_ni && f_closed && f_fresh && env_ok
                           && ((state_o == READY && f_still && !f_expires)
                               || (torque_ok_o && !f_time_up));
  reg signed [15:0] f_life_v = '0, f_life_w = '0;   // the command that it carried
  always @(posedge clk_i) begin
    if (f_life) begin
      f_age    <= '0;
      f_life_v <= f_v;
      f_life_w <= f_w;
    end else if (f_age != '1) f_age <= f_age + 1'b1;

    if (!rst_ni || state_o == TRIPPED) f_have_ref <= 1'b0;
    else if (frame_ok && (state_o == READY || f_life)) begin
      f_have_ref <= 1'b1;
      f_ref_seq  <= f_seq;
    end
  end

  // Re-armed: the reset button has been up, then down for HOLD_CYCLES, then up
  // again, all with the E-stop loop closed and since torque was last removed or the
  // last reset expired.
  reg         f_seen_up  = 1'b0;
  reg  [31:0] f_down_for = '0;
  reg         f_rearmed  = 1'b0;
  reg         f_was_on   = 1'b0;
  wire        f_lost     = f_was_on && !torque_ok_o;
  wire        f_reset_ok = f_closed && !f_pressed && f_seen_up && f_down_for >= HOLD_CYCLES;
  always @(posedge clk_i) begin
    f_was_on <= rst_ni && torque_ok_o;
    if (!rst_ni || !f_closed || torque_ok_o || f_expires) begin
      f_seen_up  <= 1'b0;
      f_down_for <= '0;
    end else if (!f_pressed) begin
      f_seen_up  <= 1'b1;
      f_down_for <= '0;
    end else if (f_seen_up && f_down_for != '1) begin
      f_down_for <= f_down_for + 1'b1;
    end
    if (!rst_ni || !f_closed || f_lost || f_expires) f_rearmed <= 1'b0;
    else if (f_reset_ok)                             f_rearmed <= 1'b1;
  end

  // ==========================================================================
  // Safety
  // ==========================================================================

  // P1. An open E-stop loop kills the output in the same instant, with or without
  //     a running clock. The trip is latched at the third clock edge, unless the loop
  //     has closed again before the first.
  always @* P1_estop_is_immediate: assert (estop_ni || !pump_o);
  always @(posedge clk_i)
    if (f_edges > 3 && !$past(estop_ni, 3))
      P1_estop_is_latched: assert (state_o == TRIPPED && !torque_ok_o);

  // P2. Torque implies a sign of life within the last WDT_CYCLES cycles.
  always @(posedge clk_i) if (f_edges != 0)
    P2_watchdog: assert (!torque_ok_o || f_age < WDT_CYCLES);

  // P3. While torque is on, the command on the output is the one from the last sign
  //     of life, which the envelope accepted. A fresh frame that the envelope
  //     rejects removes torque on the next clock edge.
  always @(posedge clk_i) if (f_edges != 0) begin
    if (torque_ok_o) P3_output_was_checked: assert (v_o == f_life_v && w_o == f_life_w);
    if ($past(f_fresh && !env_ok)) P3_bad_command_trips: assert (!torque_ok_o);
  end

  // P4. Once torque has been removed, for any reason and at power-up, it stays off
  //     until the operator has worked the reset button; a reset that has expired does
  //     not count. Nothing that the ROS side sends appears in this condition.
  always @(posedge clk_i) if (f_edges != 0)
    P4_only_the_button_rearms: assert (!torque_ok_o || f_rearmed);

  // P5. Torque comes back only on a fresh frame that commands zero speed.
  always @(posedge clk_i)
    if (f_edges != 0 && !$past(torque_ok_o) && torque_ok_o)
      P5_starts_from_standstill: assert ($past(f_life && f_still) && v_o == 0 && w_o == 0);

  // P9. A reset does not keep. If no start follows within WAIT_CYCLES, the monitor is
  //     tripped again, and from then on P4 asks for the button again.
  always @(posedge clk_i) if (f_edges != 0)
    P9_reset_expires: assert (state_o != READY || f_waited < WAIT_CYCLES);

  // ==========================================================================
  // Service. A monitor that never enables the motors satisfies P1..P5 and P9.
  // ==========================================================================

  // P6. When nothing is wrong the monitor does not get in the way: the button
  //     re-arms, the reset then waits, a standstill frame starts, good commands pass
  //     on the next clock edge, and nothing else changes anything.
  always @(posedge clk_i) if (f_edges != 0 && $past(rst_ni && f_closed)) begin
    if ($past(state_o == TRIPPED && f_reset_ok))
      P6_button_rearms: assert (state_o == READY);
    if ($past(state_o == READY && !f_expires && f_fresh && f_still))
      P6_standstill_starts: assert (torque_ok_o);
    if ($past(state_o == READY && !f_expires && !(f_fresh && f_still)))
      P6_reset_waits: assert (state_o == READY);
    if ($past(torque_ok_o && !f_time_up && f_fresh && env_ok))
      P6_good_command_passes: assert (torque_ok_o && v_o == $past(f_v) && w_o == $past(f_w));
    if ($past(torque_ok_o && !f_time_up && !f_fresh))
      P6_otherwise_nothing_changes:
        assert (torque_ok_o && v_o == $past(v_o) && w_o == $past(w_o));
  end

  // P7. With torque on and the E-stop loop closed, the pump pin switches every
  //     PUMP_HALF cycles. Without torque, the pin and the command are zero.
  reg [31:0] f_level_for = '0;                  // cycles since the pin should have switched
  always @(posedge clk_i) begin
    if (!rst_ni || !torque_ok_o || f_level_for >= PUMP_HALF - 1) f_level_for <= '0;
    else                                                         f_level_for <= f_level_for + 1'b1;
  end
  always @(posedge clk_i) if (f_edges != 0) begin
    if (torque_ok_o && estop_ni && $past(torque_ok_o && estop_ni && rst_ni))
      P7_pump_pin_switches:
        assert ((pump_o != $past(pump_o)) == ($past(f_level_for) == PUMP_HALF - 1));
    if (!torque_ok_o) P7_all_off: assert (!pump_o && v_o == 0 && w_o == 0);
  end

  // P8. The fault code names the first cause of the trip and keeps it.
  always @(posedge clk_i) if (f_edges != 0) begin
    if (!$past(rst_ni))
      P8_power_on: assert (fault_o == F_POWER_ON);
    else if ($past(state_o) != TRIPPED && state_o == TRIPPED)
      P8_first_cause: assert (fault_o == ($past(!f_closed)          ? F_ESTOP    :
                                          $past(state_o == READY)   ? F_NO_START :
                                          $past(f_fresh && !env_ok) ? F_ENVELOPE : F_WATCHDOG));
    else
      P8_kept: assert (fault_o == $past(fault_o));
  end

  // Good paths that must exist: the machine is driven, and a curve in which both
  // speeds are legal and their product is not gets as far as the check.
  always @(posedge clk_i) if (f_edges != 0) begin
    C1_drives:         cover (torque_ok_o && pump_o && v_o != 0 && w_o != 0);
    C2_curve_too_fast: cover (torque_ok_o && f_fresh && !env_ok && f_v == 1800 && f_w == 1200);
  end

`ifdef FORMAL_INVARIANTS
  // ==========================================================================
  // Invariants. Not requirements: they describe the internal state well enough
  // for induction to start from any reachable cycle, however late. They are proved
  // together with the properties, never assumed.
  // ==========================================================================
  always @(posedge clk_i) if (f_edges != 0) begin
    I_state_legal:   assert (state_q == TRIPPED || state_q == READY || state_q == RUN);
    I_loop_sync:     assert (estop_sync_q == f_loop);
    I_btn_sync:      assert (btn_sync_q == f_btn);
    I_wdt_is_age:    assert (state_q != RUN || wdt_q == f_age);
    I_wait_matches:  assert (state_q != READY || wait_q == f_waited);
    I_hold_is_press: assert (state_q != TRIPPED
                             || hold_q == ((f_down_for > HOLD_CYCLES) ? HOLD_CYCLES : f_down_for));
    I_idle_is_up:    assert (state_q != TRIPPED || btn_idle_q == f_seen_up);
    I_up_came_first: assert (hold_q == 0 || btn_idle_q);
    I_hold_at_rest:  assert (state_q == TRIPPED || hold_q == 0);
    I_after_loss:    assert (!f_lost || (state_q == TRIPPED && hold_q == 0 && !btn_idle_q));
    I_rearmed:       assert (state_q == TRIPPED || f_rearmed);
    I_run_synced:    assert (state_q != RUN || synced_q);
    I_ref_matches:   assert (state_q == TRIPPED || synced_q == f_have_ref);
    I_ref_value:     assert (state_q == TRIPPED || !synced_q || last_seq_q == f_ref_seq);
    I_pump_count:    assert (pump_cnt_q == f_level_for);
  end
`endif
