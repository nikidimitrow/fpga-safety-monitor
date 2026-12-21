// SPDX-License-Identifier: Apache-2.0
//
// tb_top: the monitor, exactly as synthesised, next to a plain heartbeat watchdog
// that listens to the same wire.

`timescale 1ns / 1ns
`default_nettype none

module tb_top (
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
    output wire        [2:0]  fault_o,
    output wire               heartbeat_ok_o
);
  safety_monitor u_monitor (.*);
  heartbeat_only u_plain (.clk_i, .rst_ni, .uart_rx_i, .torque_ok_o(heartbeat_ok_o));
endmodule

`default_nettype wire
