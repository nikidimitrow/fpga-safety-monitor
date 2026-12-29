// SPDX-License-Identifier: Apache-2.0
//
// report: says on a serial line what the monitor shows on its outputs. One line of text
// after every change, and one every PERIOD cycles, so that silence means trouble:
//
//     2 0 1 0 0320 00C8
//     | | | | |    '--- w_o, hexadecimal, two's complement
//     | | | | '-------- v_o, the same
//     | | | '---------- 1 = button pressed
//     | | '------------ 1 = E-stop loop closed
//     | '-------------- fault_o
//     '---------------- state_o
//
// It only listens. The monitor does not know that it exists.

`default_nettype none

module report #(
    parameter int unsigned CLKS_PER_BIT = 10,
    parameter int unsigned PERIOD       = 500_000
) (
    input  wire         clk_i,
    input  wire         rst_ni,
    input  wire  [1:0]  state_i,
    input  wire  [2:0]  fault_i,
    input  wire         estop_ni,   // asynchronous, and so is the button
    input  wire         btn_ni,
    input  wire  [15:0] v_i,
    input  wire  [15:0] w_i,
    output logic        tx_o
);

  logic [1:0] estop_q, btn_q;
  always_ff @(posedge clk_i) begin
    estop_q <= {estop_q[0], estop_ni};
    btn_q   <= {btn_q[0], !btn_ni};
  end

  // A line is sent from a copy, so all of it belongs to the same moment.
  logic [1:0]  state_q;
  logic [2:0]  fault_q;
  logic        closed_q, pressed_q;
  logic [15:0] v_q, w_q;
  wire         changed = {state_i, fault_i, estop_q[1], btn_q[1], v_i, w_i}
                      != {state_q, fault_q, closed_q, pressed_q, v_q, w_q};

  function automatic logic [7:0] hex(input logic [3:0] x);
    hex = (x < 4'd10) ? 8'h30 + {4'h0, x} : 8'h37 + {4'h0, x};
  endfunction

  localparam int unsigned CHARS = 18;
  wire [8*CHARS-1:0] text = {
      hex({2'b00, state_q}), 8'h20, hex({1'b0, fault_q}), 8'h20,
      hex({3'b000, closed_q}), 8'h20, hex({3'b000, pressed_q}), 8'h20,
      hex(v_q[15:12]), hex(v_q[11:8]), hex(v_q[7:4]), hex(v_q[3:0]), 8'h20,
      hex(w_q[15:12]), hex(w_q[11:8]), hex(w_q[7:4]), hex(w_q[3:0]), 8'h0A
  };

  localparam int unsigned CntW = $clog2(CLKS_PER_BIT);
  localparam int unsigned TimW = $clog2(PERIOD);
  logic            busy_q;
  logic [4:0]      chr_q;                   // 0 is the first character
  logic [3:0]      bit_q;                   // 0 start, 1..8 data, 9 stop
  logic [CntW-1:0] cnt_q;
  logic [TimW-1:0] tim_q;
  wire  [7:0]      chr   = text[8 * (CHARS - 1 - 32'(chr_q)) +: 8];
  wire  [9:0]      frame = {1'b1, chr, 1'b0};

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      {state_q, fault_q, closed_q, pressed_q, v_q, w_q} <= '0;
      busy_q <= 1'b0;
      chr_q  <= '0;
      bit_q  <= '0;
      cnt_q  <= '0;
      tim_q  <= '0;
      tx_o   <= 1'b1;
    end else begin
      tx_o <= busy_q ? frame[bit_q] : 1'b1;
      if (!busy_q) begin
        tim_q <= tim_q + 1'b1;
        if (changed || tim_q == TimW'(PERIOD - 1)) begin
          {state_q, fault_q, closed_q, pressed_q, v_q, w_q}
              <= {state_i, fault_i, estop_q[1], btn_q[1], v_i, w_i};
          busy_q <= 1'b1;
          tim_q  <= '0;
        end
      end else if (cnt_q != CntW'(CLKS_PER_BIT - 1)) begin
        cnt_q <= cnt_q + 1'b1;
      end else begin
        cnt_q <= '0;
        bit_q <= (bit_q == 4'd9) ? '0 : bit_q + 1'b1;
        if (bit_q == 4'd9) begin
          chr_q  <= (chr_q == 5'(CHARS - 1)) ? '0 : chr_q + 1'b1;
          busy_q <= (chr_q != 5'(CHARS - 1));
        end
      end
    end
  end

endmodule

`default_nettype wire
