// SPDX-License-Identifier: Apache-2.0
//
// Property of frame_check. Included inside the module by the frame task of monitor.sby.
//
// P0 ties frame_ok_o to the link itself, so everything proved in safety_core about
// "a good frame" is a statement about the last ten bytes on the wire: whatever is
// reported was really sent, and what is sent cleanly is really reported.

  reg f_started = 1'b0;                         // the first clock edge has passed
  always @(posedge clk_i) f_started <= 1'b1;
  always @* if (!f_started) assume (!rst_ni);   // power-on reset; everything else is free

  // --------------------------------------------------------------------------
  // Reference: a second recogniser that shares no code with the RTL. It follows
  // all ten alignments at once, so it cannot be out of step with the wire.
  //
  //   f_is[k]   the last k bytes on the wire are the first k bytes of a good frame
  //   f_rem(k)  the CRC remainder over bytes 1..7 of that frame, as far as it got
  //
  // The CRC is textbook long division by 0x3D65, bits in the order they travel.
  // --------------------------------------------------------------------------
  function automatic [15:0] f_divide(input [15:0] rem, input [7:0] data);
    integer b;
    begin
      f_divide = rem;
      for (b = 0; b < 8; b = b + 1)
        f_divide = {f_divide[14:0], 1'b0} ^ ((f_divide[15] ^ data[b]) ? 16'h3D65 : 16'h0000);
    end
  endfunction

  function automatic [15:0] f_as_sent(input [15:0] rem);     // inverted, first bit lowest
    integer b;
    for (b = 0; b < 16; b = b + 1) f_as_sent[b] = ~rem[15-b];
  endfunction

  reg  [9:1]      f_is   = '0;
  reg  [16*9-1:0] f_rems = '0;                  // f_rem(k) sits at 16*(k-1)
  reg  [71:0]     f_hist = '0;                  // the nine bytes before the present one
  wire [15:0]     f_sent8 = f_as_sent(f_rems[16*7+:16]);
  wire [15:0]     f_sent9 = f_as_sent(f_rems[16*8+:16]);

  integer n;
  always @(posedge clk_i) if (rx_valid_i) begin
    f_hist  <= {f_hist[63:0], rx_byte_i};
    f_is[1] <= (rx_byte_i == 8'hA5);
    f_is[2] <= f_is[1] && (rx_byte_i == 8'h51);
    for (n = 3; n <= 8; n = n + 1) f_is[n] <= f_is[n-1];
    f_is[9] <= f_is[8] && (rx_byte_i == f_sent8[7:0]);
    f_rems[0+:16] <= 16'h0000;
    for (n = 2; n <= 8; n = n + 1)
      f_rems[16*(n-1)+:16] <= f_divide((n == 2) ? 16'h0000 : f_rems[16*(n-2)+:16], rx_byte_i);
    f_rems[16*8+:16] <= f_rems[16*7+:16];
  end
  wire f_good = rx_valid_i && f_is[9] && (rx_byte_i == f_sent9[15:8]);

  // --------------------------------------------------------------------------
  // P0. A frame is reported only if the last ten bytes really were one, and the
  //     fields handed on are the ones that were sent.
  // --------------------------------------------------------------------------
  always @* if (f_started && frame_ok_o) begin
    P0_is_a_frame: assert (f_good);
    P0_fields:     assert (seq_o == {f_hist[47:40], f_hist[55:48]} &&
                           v_o   == {f_hist[31:24], f_hist[39:32]} &&
                           w_o   == {f_hist[15:8],  f_hist[23:16]});
  end

  // P0, the other direction. A good frame is reported if it starts after a reset, after
  // more than GAP_CYCLES of silence, right after another reported frame, or anywhere
  // else as long as the nine bytes before it hold no false start, the pair A5 51.
  //
  //   f_due[k]  a good frame that began k bytes ago has to be reported
  reg  [31:0] f_quiet = '1;                     // cycles since the last byte
  wire        f_gap   = (f_quiet > GAP_CYCLES);
  reg         f_rest  = 1'b1;                   // no byte since a reset or a reported frame
  wire [7:0]  f_false;                          // where in the last nine bytes a pair sits
  genvar p;
  generate
    for (p = 0; p < 8; p = p + 1) begin : g_false
      assign f_false[p] = (f_hist[8*p+:16] == 16'hA551);
    end
  endgenerate
  reg  [9:1]  f_due   = '0;
  always @(posedge clk_i) begin
    if (!rst_ni || rx_valid_i) f_quiet <= '0;
    else if (f_quiet != '1)    f_quiet <= f_quiet + 1'b1;
    if (!rst_ni)               f_rest <= 1'b1;
    else if (rx_valid_i)       f_rest <= frame_ok_o;
    if (!rst_ni)               f_due <= '0;
    else if (rx_valid_i)       f_due <= {f_due[8:1] & {8{!f_gap}}, f_rest || f_gap || f_false == 0};
  end
  always @* if (f_started && rst_ni && f_good && f_due[9] && !f_gap)
    P0_none_missed: assert (frame_ok_o);

`ifdef FORMAL_INVARIANTS
  // Invariants for induction: after k bytes of a frame, the registers of the RTL
  // agree with the recogniser at alignment k and with the bytes on the wire.
  genvar k, j;
  generate
    for (k = 1; k <= 9; k = k + 1) begin : g_inv
      always @(posedge clk_i) if (f_started && idx_q == k) begin
        if (k <= 8) I_is:       assert (f_is[k]);
        if (k == 9) I_is_last:  assert (f_is[9] == (data_q[55:48] == f_sent9[7:0]));
        if (k == 1) I_crc_zero: assert (crc_q == 16'h0000);
        else        I_crc:      assert (~crc_q == f_as_sent(f_rems[16*(k-1)+:16]));
      end
      for (j = 0; j < k - 2; j = j + 1) begin : g_data
        always @(posedge clk_i) if (f_started && idx_q == k)
          I_data: assert (data_q[55-8*j-:8] == f_hist[8*j+:8]);
      end
    end
  endgenerate
  generate
    for (k = 1; k <= 9; k = k + 1) begin : g_due
      always @(posedge clk_i) if (f_started && f_is[k]) begin
        I_sof: assert (f_hist[8*k-1-:8] == 8'hA5);
        if (f_due[k] && !f_gap) I_in_step: assert (idx_q == k);
      end
      if (k >= 2) begin : g_id
        always @(posedge clk_i) if (f_started && f_is[k]) I_id: assert (f_hist[8*k-9-:8] == 8'h51);
      end
    end
  endgenerate
  always @(posedge clk_i) if (f_started) begin
    I_idx_range: assert (idx_q <= 9);
    I_gap:       assert (gap_q == ((f_quiet > GAP_CYCLES) ? GAP_CYCLES : f_quiet));
    I_at_rest:   assert (!(f_rest || f_gap) || idx_q == 0);
  end
`endif
