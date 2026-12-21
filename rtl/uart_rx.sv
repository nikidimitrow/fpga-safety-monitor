// SPDX-License-Identifier: Apache-2.0
//
// uart_rx: 8N1 receiver. It sits on the ROS side of the boundary: safety_core is
// proved for any byte at any time, so a fault in here can stop the machine but
// cannot keep it running.

`default_nettype none

module uart_rx #(
    parameter int unsigned CLKS_PER_BIT = 10   // 1 Mbaud at 10 MHz
) (
    input  wire        clk_i,
    input  wire        rst_ni,
    input  wire        rx_i,
    output logic       valid_o,   // one cycle per byte with a good stop bit
    output logic [7:0] byte_o
);

  localparam int unsigned CntW = $clog2(CLKS_PER_BIT);

  logic [1:0]      sync_q;
  logic [CntW-1:0] cnt_q;
  logic [3:0]      bit_q;     // 0 idle, 1 start, 2..9 data, 10 stop
  wire             rx = sync_q[1];

  always_ff @(posedge clk_i) begin
    if (!rst_ni) begin
      sync_q  <= 2'b11;
      cnt_q   <= '0;
      bit_q   <= '0;
      valid_o <= 1'b0;
      byte_o  <= '0;
    end else begin
      sync_q  <= {sync_q[0], rx_i};
      valid_o <= 1'b0;
      if (bit_q == 4'd0) begin
        cnt_q <= CntW'(CLKS_PER_BIT / 2);
        if (!rx) bit_q <= 4'd1;
      end else if (cnt_q != '0) begin
        cnt_q <= cnt_q - 1'b1;
      end else begin
        cnt_q <= CntW'(CLKS_PER_BIT - 1);
        case (bit_q)
          4'd1:    bit_q <= rx ? 4'd0 : 4'd2;   // a glitch, not a start bit
          4'd10: begin
            bit_q   <= 4'd0;
            valid_o <= rx;
          end
          default: begin
            byte_o <= {rx, byte_o[7:1]};
            bit_q  <= bit_q + 1'b1;
          end
        endcase
      end
    end
  end

endmodule

`default_nettype wire
