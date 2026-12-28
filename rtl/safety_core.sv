// SPDX-License-Identifier: Apache-2.0
//
// safety_core: decides, every clock cycle, whether the motors may have torque.
//
// Left of this module is Linux and ROS 2, which carry no safety claim. The only
// thing that crosses is a stream of bytes, and nothing is assumed about it: the
// proof lets the bytes take any value at any time.
//
// Rules, in the order they are proved in formal/safety_core_props.svh:
//   P1  an open E-stop loop kills the output with no clock edge involved
//   P2  no fresh, valid frame for WDT_CYCLES means no torque
//   P3  a command outside the envelope is never passed on, and removes torque
//   P4  after a trip, only a press and release of the reset button re-arms
//   P5  torque comes back only on a fresh zero-speed command
//   P9  a reset that no start follows within WAIT_CYCLES expires
//
// Every all-zeros register value is the safe one, so a device that wakes up
// without a reset wakes up tripped.

`default_nettype none

module safety_core #(
    // Times are in clock cycles, so the proof and the bitstream share the numbers.
    parameter int unsigned WDT_CYCLES  = 1_000_000,  // 100 ms at 10 MHz
    parameter int unsigned HOLD_CYCLES = 500_000,    // 50 ms: how long reset is held
    parameter int unsigned WAIT_CYCLES = 50_000_000, // 5 s: how long it then waits for a start
    parameter int unsigned GAP_CYCLES  = 2_000,      // 200 us of silence ends a frame
    parameter int unsigned PUMP_HALF   = 500,        // 10 kHz output at 10 MHz
    parameter int unsigned MAX_GAP     = 5,          // counter may advance by 1..5
    parameter int unsigned V_MAX       = 2_000,      // mm/s
    parameter int unsigned W_MAX       = 1_500,      // mrad/s
    parameter int unsigned ALAT_MAX    = 1_500_000   // |v*w| in um/s^2, so 1.5 m/s^2
) (
    input  wire                clk_i,
    input  wire                rst_ni,

    // From the ROS side. Untrusted.
    input  wire                rx_valid_i,
    input  wire         [7:0]  rx_byte_i,

    // From the operator. Both are asynchronous to clk_i.
    input  wire                estop_ni,     // normally closed loop: 0 = open = stop
    input  wire                reset_btn_i,  // 1 = pressed

    // To the power stage.
    output wire                pump_o,       // toggles while torque is permitted
    output wire                torque_ok_o,  // the same decision as a level, status only
    output wire signed  [15:0] v_o,          // last command that passed every check
    output wire signed  [15:0] w_o,
    output wire         [1:0]  state_o,
    output wire         [2:0]  fault_o       // first cause of the present trip
);

  localparam logic [1:0] TRIPPED = 2'd0, READY = 2'd1, RUN = 2'd2;
  localparam logic [2:0] F_POWER_ON = 3'd0, F_ESTOP = 3'd1, F_WATCHDOG = 3'd2,
                         F_ENVELOPE = 3'd3, F_STATE = 3'd4, F_NO_START = 3'd5;

  logic [1:0] state_q;
  logic [2:0] fault_q;

  // ------------------------------------------------------------------------
  // Operator inputs: two flip-flops each before the state machine sees them.
  // ------------------------------------------------------------------------
  logic [1:0] estop_sync_q, btn_sync_q;
  always_ff @(posedge clk_i) begin
    if (!rst_ni) begin
      estop_sync_q <= 2'b00;
      btn_sync_q   <= 2'b00;
    end else begin
      estop_sync_q <= {estop_sync_q[0], estop_ni};
      btn_sync_q   <= {btn_sync_q[0], reset_btn_i};
    end
  end
  wire estop_ok = estop_sync_q[1];
  wire btn      = btn_sync_q[1];

  // ------------------------------------------------------------------------
  // Manual reset: released, then held for HOLD_CYCLES, then released again,
  // all of it after the trip and with the E-stop loop closed. A button that is
  // taped down before the trip never completes the sequence.
  // ------------------------------------------------------------------------
  localparam int unsigned HoldW = $clog2(HOLD_CYCLES + 1);
  logic             btn_idle_q;
  logic [HoldW-1:0] hold_q;
  wire              hold_done = (hold_q == HoldW'(HOLD_CYCLES));
  wire              reset_evt = hold_done && !btn;

  always_ff @(posedge clk_i) begin
    if (!rst_ni || state_q != TRIPPED || !estop_ok) begin
      btn_idle_q <= 1'b0;
      hold_q     <= '0;
    end else if (!btn) begin
      btn_idle_q <= 1'b1;
      hold_q     <= '0;
    end else if (btn_idle_q && !hold_done) begin
      hold_q     <= hold_q + 1'b1;
    end
  end

  // ------------------------------------------------------------------------
  // Frame check and envelope.
  // ------------------------------------------------------------------------
  wire               frame_ok;
  wire        [15:0] f_seq;
  wire signed [15:0] f_v, f_w;
  frame_check #(
      .GAP_CYCLES(GAP_CYCLES)
  ) u_frame (
      .clk_i, .rst_ni, .rx_valid_i, .rx_byte_i,
      .frame_ok_o(frame_ok), .seq_o(f_seq), .v_o(f_v), .w_o(f_w)
  );

  wire env_ok;
  envelope #(
      .V_MAX(V_MAX), .W_MAX(W_MAX), .ALAT_MAX(ALAT_MAX)
  ) u_env (
      .v_i(f_v), .w_i(f_w), .ok_o(env_ok)
  );

  // Fresh = the counter moved forward by 1..MAX_GAP since the last good frame.
  // A repeated frame is a zero step, so it is not fresh and feeds nothing.
  logic        synced_q;
  logic [15:0] last_seq_q;
  wire  [15:0] step     = f_seq - last_seq_q;
  wire         fresh    = frame_ok && synced_q && (step != '0) && (step <= 16'(MAX_GAP));
  wire         zero_cmd = (f_v == '0) && (f_w == '0);

  // ------------------------------------------------------------------------
  // Watchdog, start timer and state machine. Checks are in priority order: reasons
  // to stop come before reasons to continue.
  // ------------------------------------------------------------------------
  localparam int unsigned WdtW = $clog2(WDT_CYCLES);
  logic        [WdtW-1:0] wdt_q;
  logic signed [15:0]     v_q, w_q;
  wire                    wdt_expired = (wdt_q >= WdtW'(WDT_CYCLES - 1));

  // A reset stands for one look at the machine. If no start follows, that look goes
  // out of date, so the reset expires and the button is needed again.
  localparam int unsigned WaitW = $clog2(WAIT_CYCLES);
  logic [WaitW-1:0] wait_q;
  wire              wait_expired = (wait_q >= WaitW'(WAIT_CYCLES - 1));

  always_ff @(posedge clk_i) begin
    if (!rst_ni) begin
      state_q    <= TRIPPED;
      fault_q    <= F_POWER_ON;
      synced_q   <= 1'b0;
      last_seq_q <= '0;
      wdt_q      <= '0;
      wait_q     <= '0;
      v_q        <= '0;
      w_q        <= '0;
    end else begin
      wdt_q <= (state_q == RUN) ? wdt_q + 1'b1 : '0;
      wait_q <= (state_q == READY) ? wait_q + 1'b1 : '0;

      if (!estop_ok) begin
        state_q <= TRIPPED;
        if (state_q != TRIPPED) fault_q <= F_ESTOP;
      end else begin
        case (state_q)
          TRIPPED: begin
            synced_q <= 1'b0;
            if (reset_evt) state_q <= READY;
          end

          // Torque is still off. The first good frame only sets the counter, so
          // a frozen buffer cannot get past this state.
          READY: if (wait_expired) begin
            state_q <= TRIPPED;
            fault_q <= F_NO_START;
          end else if (frame_ok) begin
            synced_q   <= 1'b1;
            last_seq_q <= f_seq;
            if (fresh && zero_cmd) begin
              state_q <= RUN;
              v_q     <= '0;
              w_q     <= '0;
            end
          end

          RUN: begin
            if (fresh && !env_ok) begin
              state_q <= TRIPPED;
              fault_q <= F_ENVELOPE;
            end else if (wdt_expired) begin
              state_q <= TRIPPED;
              fault_q <= F_WATCHDOG;
            end else if (fresh) begin
              wdt_q      <= '0;
              last_seq_q <= f_seq;
              v_q        <= f_v;
              w_q        <= f_w;
            end
          end

          default: begin
            state_q <= TRIPPED;
            fault_q <= F_STATE;
          end
        endcase
      end
    end
  end

  // ------------------------------------------------------------------------
  // Output stage. The permission is a square wave for an AC-coupled charge pump,
  // not a level: a stopped clock, a dead FPGA or a stuck pin gives no edges, and
  // no edges means no torque. The raw E-stop loop gates the pin directly.
  // ------------------------------------------------------------------------
  localparam int unsigned PumpW = $clog2(PUMP_HALF + 1);
  logic [PumpW-1:0] pump_cnt_q;
  logic             pump_q;
  always_ff @(posedge clk_i) begin
    if (!rst_ni || state_q != RUN) begin
      pump_cnt_q <= '0;
      pump_q     <= 1'b0;
    end else if (pump_cnt_q >= PumpW'(PUMP_HALF - 1)) begin
      pump_cnt_q <= '0;
      pump_q     <= !pump_q;
    end else begin
      pump_cnt_q <= pump_cnt_q + 1'b1;
    end
  end

  assign torque_ok_o = (state_q == RUN);
  assign pump_o      = pump_q && torque_ok_o && estop_ni;
  assign v_o         = torque_ok_o ? v_q : '0;
  assign w_o         = torque_ok_o ? w_q : '0;
  assign state_o     = state_q;
  assign fault_o     = fault_q;

`ifdef FORMAL_CORE
  `include "safety_core_props.svh"
`endif

endmodule

`default_nettype wire
