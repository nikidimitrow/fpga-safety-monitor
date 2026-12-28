// SPDX-License-Identifier: Apache-2.0
//
// safety_monitor: the synthesisable top, one UART pin in, one charge-pump pin out.

`default_nettype none

module safety_monitor #(
    parameter int unsigned CLK_HZ   = 10_000_000,
    parameter int unsigned BAUD     = 1_000_000,
    parameter int unsigned WDT_MS   = 100,
    parameter int unsigned HOLD_MS  = 50,
    parameter int unsigned WAIT_MS  = 5_000,
    parameter int unsigned PUMP_HZ  = 10_000,
    parameter int unsigned MAX_GAP  = 5,
    parameter int unsigned V_MAX    = 2_000,
    parameter int unsigned W_MAX    = 1_500,
    parameter int unsigned ALAT_MAX = 1_500_000
) (
    input  wire               clk_i,
    input  wire               rst_ni,
    input  wire               uart_rx_i,
    input  wire               estop_ni,
    input  wire               reset_btn_i,
    output wire               pump_o,
    output wire               torque_ok_o,
    output wire signed [15:0] v_o,
    output wire signed [15:0] w_o,
    output wire        [1:0]  state_o,
    output wire        [2:0]  fault_o
);

  // Reset may come at any time, but it is released in step with the clock.
  logic [1:0] rst_sync_q;
  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) rst_sync_q <= 2'b00;
    else         rst_sync_q <= {rst_sync_q[0], 1'b1};
  end
  wire rst_n = rst_sync_q[1];

  wire       rx_valid;
  wire [7:0] rx_byte;

  uart_rx #(
      .CLKS_PER_BIT(CLK_HZ / BAUD)
  ) u_uart (
      .clk_i, .rst_ni(rst_n), .rx_i(uart_rx_i), .valid_o(rx_valid), .byte_o(rx_byte)
  );

  safety_core #(
      .WDT_CYCLES (CLK_HZ / 1000 * WDT_MS),
      .HOLD_CYCLES(CLK_HZ / 1000 * HOLD_MS),
      .WAIT_CYCLES(CLK_HZ / 1000 * WAIT_MS),
      .GAP_CYCLES (CLK_HZ / BAUD * 200),        // the length of two frames
      .PUMP_HALF  (CLK_HZ / PUMP_HZ / 2),
      .MAX_GAP    (MAX_GAP),
      .V_MAX      (V_MAX),
      .W_MAX      (W_MAX),
      .ALAT_MAX   (ALAT_MAX)
  ) u_core (
      .clk_i, .rst_ni(rst_n),
      .rx_valid_i(rx_valid), .rx_byte_i(rx_byte),
      .estop_ni, .reset_btn_i,
      .pump_o, .torque_ok_o, .v_o, .w_o, .state_o, .fault_o
  );

endmodule

`default_nettype wire
