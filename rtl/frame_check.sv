// SPDX-License-Identifier: Apache-2.0
//
// frame_check: finds frames in the byte stream and reports the well-formed ones.
//
//   byte  0     1        2..3   4..5         6..7          8..9
//         0xA5  Data ID  seq    v [mm/s]     w [mrad/s]    CRC-16/DNP over bytes 1..7
//
// Multi-byte fields are little endian. frame_ok_o is high for one cycle, together
// with the last byte. It says "well formed", not "fresh" and not "safe": those are
// decided in safety_core.

`default_nettype none

module frame_check #(
    parameter logic [7:0]  SOF        = 8'hA5,
    parameter logic [7:0]  DATA_ID    = 8'h51,
    parameter int unsigned GAP_CYCLES = 2_000
) (
    input  wire                clk_i,
    input  wire                rst_ni,
    input  wire                rx_valid_i,
    input  wire         [7:0]  rx_byte_i,
    output wire                frame_ok_o,
    output wire         [15:0] seq_o,
    output wire signed  [15:0] v_o,
    output wire signed  [15:0] w_o
);

  // CRC-16/DNP: polynomial 0x3D65 (0xA6BC bit-reversed), init 0, output inverted.
  // Check value over "123456789" is 0xEA82.
  function automatic logic [15:0] crc_step(input logic [15:0] crc, input logic [7:0] data);
    logic [15:0] c;
    c = crc ^ {8'h00, data};
    for (int i = 0; i < 8; i++) c = c[0] ? ((c >> 1) ^ 16'hA6BC) : (c >> 1);
    crc_step = c;
  endfunction

  logic [3:0]  idx_q;       // number of bytes of the present frame already taken
  logic [15:0] crc_q;
  logic [55:0] data_q;      // bytes 2..8, newest on top: {crc_lo, w, v, seq}

  // Silence between frames puts the parser back at the start of a frame.
  localparam int unsigned GapW = $clog2(GAP_CYCLES + 1);
  logic [GapW-1:0] gap_q;
  wire             gap_hit = (gap_q >= GapW'(GAP_CYCLES));
  always_ff @(posedge clk_i) begin
    if (!rst_ni || rx_valid_i) gap_q <= '0;
    else if (!gap_hit)         gap_q <= gap_q + 1'b1;
  end

  always_ff @(posedge clk_i) begin
    if (!rst_ni) begin
      idx_q  <= '0;
      crc_q  <= '0;
      data_q <= '0;
    end else if (rx_valid_i) begin
      case (idx_q)
        4'd0: begin
          crc_q <= '0;
          idx_q <= (rx_byte_i == SOF) ? 4'd1 : 4'd0;
        end
        4'd1: if (rx_byte_i != SOF) begin   // another SOF may be the real one: stay here
          crc_q <= crc_step(crc_q, rx_byte_i);
          idx_q <= (rx_byte_i == DATA_ID) ? 4'd2 : 4'd0;
        end
        4'd2, 4'd3, 4'd4, 4'd5, 4'd6, 4'd7: begin
          crc_q  <= crc_step(crc_q, rx_byte_i);
          data_q <= {rx_byte_i, data_q[55:8]};
          idx_q  <= idx_q + 1'b1;
        end
        4'd8: begin
          data_q <= {rx_byte_i, data_q[55:8]};
          idx_q  <= 4'd9;
        end
        default: idx_q <= '0;   // byte 9: decided combinationally below
      endcase
    end else if (gap_hit) begin
      idx_q <= '0;
    end
  end

  assign frame_ok_o = rx_valid_i && (idx_q == 4'd9) && ({rx_byte_i, data_q[55:48]} == ~crc_q);
  assign seq_o      = data_q[15:0];
  assign v_o        = data_q[31:16];
  assign w_o        = data_q[47:32];

`ifdef FORMAL_FRAME
  `include "frame_check_props.svh"
`endif

endmodule

`default_nettype wire
