// SPDX-License-Identifier: Apache-2.0
//
// heartbeat_only: the usual watchdog, for comparison. Bytes keep arriving, so the
// computer must be fine. Used by the tests, not part of the design.

`default_nettype none

module heartbeat_only #(
    parameter int unsigned CLKS_PER_BIT = 10,
    parameter int unsigned WDT_CYCLES   = 1_000_000
) (
    input  wire clk_i,
    input  wire rst_ni,
    input  wire uart_rx_i,
    output wire torque_ok_o
);
  wire       valid;
  wire [7:0] unused_byte;
  uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT))
    u_uart (.clk_i, .rst_ni, .rx_i(uart_rx_i), .valid_o(valid), .byte_o(unused_byte));

  logic [31:0] quiet_q;
  always_ff @(posedge clk_i) begin
    if (!rst_ni)                   quiet_q <= WDT_CYCLES;
    else if (valid)                quiet_q <= '0;
    else if (quiet_q < WDT_CYCLES) quiet_q <= quiet_q + 1'b1;
  end
  assign torque_ok_o = (quiet_q < WDT_CYCLES);
endmodule

`default_nettype wire
