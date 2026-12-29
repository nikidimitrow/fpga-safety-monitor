// SPDX-License-Identifier: Apache-2.0
//
// evb_top: safety_monitor on the Olimex GateMateA1-EVB.
//
// Nothing in this file takes part in the decision. It adapts the monitor to the board:
// a power-on reset, a button and an LED that are active low, the outputs on a header
// for an oscilloscope, and a report line for board/check.py.

`default_nettype none

module evb_top #(
    parameter int unsigned CLK_HZ  = 10_000_000,
    parameter int unsigned BAUD    = 1_000_000,
    parameter int unsigned PUMP_HZ = 10_000
) (
    input  wire       clk_i,         // 10 MHz oscillator
    input  wire       uart_rx_i,     // from the RP2040, which is a USB serial port
    output wire       uart_tx_o,     // the report line, back the same way
    input  wire       btn_ni,        // FPGA_BUT1, 0 = pressed
    output wire       led_no,        // FPGA_LED1, 0 = lit = torque permitted

    // Header BANK_NA1
    input  wire       estop_ni,      // 1 = loop closed; the pad pulls an open loop to 0
    output wire       pump_o,
    output wire       torque_ok_o,
    output wire       uart_copy_o,   // what arrives at uart_rx_i
    output wire [1:0] state_o,
    output wire [2:0] fault_o
);

  // After configuration only registers with a starting value have a known one. These four
  // have it, and hold the reset of all the others for the first clock cycles.
  logic [2:0] por_q;
  logic       rst_nq;
  initial {rst_nq, por_q} = '0;
  always @(posedge clk_i) {rst_nq, por_q} <= {por_q, 1'b1};

  wire signed [15:0] v, w;
  safety_monitor #(
      .CLK_HZ(CLK_HZ), .BAUD(BAUD), .PUMP_HZ(PUMP_HZ)
  ) u_monitor (
      .clk_i, .rst_ni(rst_nq), .uart_rx_i, .estop_ni, .reset_btn_i(!btn_ni),
      .pump_o, .torque_ok_o, .v_o(v), .w_o(w), .state_o, .fault_o
  );

  report #(
      .CLKS_PER_BIT(CLK_HZ / BAUD), .PERIOD(CLK_HZ / 20)
  ) u_report (
      .clk_i, .rst_ni(rst_nq), .state_i(state_o), .fault_i(fault_o), .estop_ni, .btn_ni,
      .v_i(v), .w_i(w), .tx_o(uart_tx_o)
  );

  assign led_no      = !torque_ok_o;
  assign uart_copy_o = uart_rx_i;

endmodule

`default_nettype wire
