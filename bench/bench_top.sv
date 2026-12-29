// SPDX-License-Identifier: Apache-2.0
//
// bench_top: the FPGA as a test bench. It switches the supply of another board, watches its
// 3.3 V and its frames, and reports to bench/bench.py. The decisions are in power_bench.sv.

`default_nettype none

module bench_top #(
    parameter int unsigned CLK_HZ = 10_000_000,
    parameter int unsigned BAUD   = 1_000_000,
    parameter int unsigned OFF_MS = 500          // how long a cut keeps the rail down, at least
) (
    input  wire clk_i,         // 10 MHz oscillator
    input  wire uart_rx_i,     // commands from the PC, through the RP2040
    output wire uart_tx_o,     // the books, back the same way
    output wire led_no,        // FPGA_LED1, lit while the supply is on

    // Header BANK_NA1, pins that the monitor in board/ leaves alone
    output wire power_o,       // 1 closes the switch in the 5 V line
    output wire reset_o,       // 1 = the transistor across the reset button conducts
    input  wire rail_i,        // the 3.3 V of the board, divided
    input  wire frames_i       // the serial port of the board, divided
);

  // Registers have a known value after configuration only if they are given one. See
  // board/evb_top.sv.
  logic [2:0] por_q;
  logic       rst_nq;
  initial {rst_nq, por_q} = '0;
  always @(posedge clk_i) {rst_nq, por_q} <= {por_q, 1'b1};

  // Commands: the frame of the monitor with another Data ID. In place of v and w it carries
  // 32 bits, the operation in the upper four and microseconds in the rest.
  wire        cmd_byte_valid, cmd_valid;
  wire [7:0]  cmd_byte;
  wire [15:0] cmd_seq;
  wire [31:0] cmd;
  uart_rx #(.CLKS_PER_BIT(CLK_HZ / BAUD)) u_cmd_rx (
      .clk_i, .rst_ni(rst_nq), .rx_i(uart_rx_i), .valid_o(cmd_byte_valid), .byte_o(cmd_byte));
  frame_check #(.DATA_ID(8'h50)) u_cmd (
      .clk_i, .rst_ni(rst_nq), .rx_valid_i(cmd_byte_valid), .rx_byte_i(cmd_byte),
      .frame_ok_o(cmd_valid), .seq_o(cmd_seq), .v_o(cmd[15:0]), .w_o(cmd[31:16]));

  // Signs of life: the very frames that the monitor takes. One with the number of the last
  // one is not new. The last 32 bits stay in the books until the supply comes on again.
  wire        dut_byte_valid, dut_valid;
  wire [7:0]  dut_byte;
  wire [15:0] dut_seq;
  wire [31:0] dut_data;
  uart_rx #(.CLKS_PER_BIT(CLK_HZ / BAUD)) u_dut_rx (
      .clk_i, .rst_ni(rst_nq), .rx_i(frames_i), .valid_o(dut_byte_valid), .byte_o(dut_byte));
  frame_check u_dut (
      .clk_i, .rst_ni(rst_nq), .rx_valid_i(dut_byte_valid), .rx_byte_i(dut_byte),
      .frame_ok_o(dut_valid), .seq_o(dut_seq), .v_o(dut_data[15:0]), .w_o(dut_data[31:16]));

  logic [15:0] seq_q;
  logic [31:0] said_q;
  logic        any_q, was_on_q;
  wire         beat = dut_valid && power_o && (!any_q || dut_seq != seq_q);
  always_ff @(posedge clk_i) begin
    was_on_q <= power_o;
    if (!rst_nq || (power_o && !was_on_q)) {any_q, seq_q, said_q} <= '0;
    else if (beat)                         {any_q, seq_q, said_q} <= {1'b1, dut_seq, dut_data};
  end

  wire [15:0] ack;
  wire [1:0]  state;
  wire        rail, armed;
  wire [31:0] cuts, dips, frames;
  wire [27:0] now, rail_up, rail_down, on_for, alive, gap;
  power_bench #(.US_CYCLES(CLK_HZ / 1_000_000), .OFF_US(OFF_MS * 1000)) u_bench (
      .clk_i, .rst_ni(rst_nq), .cmd_valid_i(cmd_valid), .cmd_seq_i(cmd_seq), .cmd_i(cmd),
      .rail_i, .beat_i(beat), .power_o, .reset_o, .ack_o(ack), .state_o(state), .rail_o(rail),
      .armed_o(armed), .cuts_o(cuts), .dips_o(dips), .time_o(now), .rail_up_o(rail_up),
      .rail_down_o(rail_down), .cut_o(on_for), .alive_o(alive), .frames_o(frames), .gap_o(gap));

  bench_report #(.CLKS_PER_BIT(CLK_HZ / BAUD), .PERIOD(CLK_HZ / 20)) u_report (
      .clk_i, .rst_ni(rst_nq), .key_i({ack, state, armed, rail, any_q}),
      .words_i({ack, 6'h0, state, 3'h0, armed, 3'h0, rail,
                cuts, dips, 4'h0, now, 4'h0, rail_up, 4'h0, rail_down, 4'h0, on_for,
                4'h0, alive, frames, 4'h0, gap, said_q}),
      .tx_o(uart_tx_o));

  assign led_no = !power_o;

endmodule

`default_nettype wire
