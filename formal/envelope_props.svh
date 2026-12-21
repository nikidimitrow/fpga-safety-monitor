// SPDX-License-Identifier: Apache-2.0
//
// Property of envelope. Included inside the module by the envelope task of monitor.sby.
//
// E1. For all 2^32 input pairs, the module agrees with the three inequalities
//     written in plain signed integers, products and all.

  wire signed [31:0] f_v = v_i, f_w = w_i;
  wire signed [31:0] f_vmax = V_MAX, f_wmax = W_MAX, f_amax = ALAT_MAX;
  wire signed [31:0] f_a = f_v * f_w;           // |v*w| <= 2^30, so 32 bits are enough

  always @* E1_envelope_is_the_spec:
    assert (ok_o == (f_v >= -f_vmax && f_v <= f_vmax &&
                     f_w >= -f_wmax && f_w <= f_wmax &&
                     f_a >= -f_amax && f_a <= f_amax));
