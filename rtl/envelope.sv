// SPDX-License-Identifier: Apache-2.0
//
// envelope: is this (v, w) pair one the machine may execute?
//
//   |v| <= V_MAX        forward speed
//   |w| <= W_MAX        yaw rate
//   |v * w| <= ALAT_MAX lateral acceleration, a = v * w
//
// The third line is why this is not two clamps: full speed is legal, full yaw
// rate is legal, and both together can tip the machine. Replace this module to
// monitor something other than a wheeled machine; nothing else depends on it.

`default_nettype none

module envelope #(
    parameter int unsigned V_MAX    = 2_000,      // mm/s
    parameter int unsigned W_MAX    = 1_500,      // mrad/s
    parameter int unsigned ALAT_MAX = 1_500_000   // mm/s * mrad/s = um/s^2
) (
    input  wire signed [15:0] v_i,
    input  wire signed [15:0] w_i,
    output wire               ok_o
);

  // 17 bits on purpose: the magnitude of -32768 does not fit in 16.
  function automatic logic [16:0] magnitude(input logic signed [15:0] x);
    magnitude = x[15] ? (17'd0 - {1'b1, x}) : {1'b0, x};
  endfunction

  wire [16:0] v_abs = magnitude(v_i);
  wire [16:0] w_abs = magnitude(w_i);
  wire        in_v  = (v_abs <= 17'(V_MAX));
  wire        in_w  = (w_abs <= 17'(W_MAX));

  // Only the bits that can be set inside the limits go to the multiplier. For
  // anything larger in_v or in_w is already false.
  localparam int unsigned VW = $clog2(V_MAX + 1);
  localparam int unsigned WW = $clog2(W_MAX + 1);
  wire [VW+WW-1:0] alat = v_abs[VW-1:0] * w_abs[WW-1:0];

  assign ok_o = in_v && in_w && (32'(alat) <= ALAT_MAX);

`ifdef FORMAL_ENVELOPE
  `include "envelope_props.svh"
`endif

endmodule

`default_nettype wire
