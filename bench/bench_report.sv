// SPDX-License-Identifier: Apache-2.0
//
// bench_report: sends the books to the PC, a line of text each time: WORDS words of eight
// hexadecimal digits with a space after each, then four digits of CRC-16/DNP over all the
// characters before them. A line starts when key_i changes and every PERIOD cycles.

`default_nettype none

module bench_report #(
    parameter int unsigned CLKS_PER_BIT = 10,
    parameter int unsigned PERIOD       = 500_000,
    parameter int unsigned WORDS        = 11,
    parameter int unsigned KEY          = 21
) (
    input  wire                  clk_i,
    input  wire                  rst_ni,
    input  wire  [KEY-1:0]       key_i,
    input  wire  [32*WORDS-1:0]  words_i,    // the first word on top
    output logic                 tx_o
);

  function automatic logic [15:0] crc_step(input logic [15:0] crc, input logic [7:0] data);
    logic [15:0] c;
    c = crc ^ {8'h00, data};
    for (int i = 0; i < 8; i++) c = c[0] ? ((c >> 1) ^ 16'hA6BC) : (c >> 1);
    crc_step = c;
  endfunction

  function automatic logic [7:0] hex(input logic [3:0] x);
    hex = (x < 4'd10) ? 8'h30 + {4'h0, x} : 8'h37 + {4'h0, x};
  endfunction

  localparam int unsigned CntW = $clog2(CLKS_PER_BIT);
  localparam int unsigned TimW = $clog2(PERIOD);
  localparam int unsigned WrdW = $clog2(WORDS + 1);

  logic [KEY-1:0]      key_q;
  logic [32*WORDS-1:0] data_q;                 // a copy, so a line belongs to one moment
  logic [15:0]         crc_q;
  logic [TimW-1:0]     tim_q;
  logic                busy_q;
  logic [WrdW-1:0]     word_q;
  logic [3:0]          chr_q;                  // in the word
  logic [3:0]          bit_q;                  // 0 start, 1..8 data, 9 stop
  logic [CntW-1:0]     cnt_q;

  wire       is_crc = (word_q == WrdW'(WORDS));
  wire       is_end = (chr_q == (is_crc ? 4'd4 : 4'd8));
  wire [7:0] chr    = !is_end ? hex(is_crc ? ~crc_q[15:12] : data_q[32*WORDS-1 -: 4])
                    : is_crc ? 8'h0A : 8'h20;
  wire [9:0] frame  = {1'b1, chr, 1'b0};

  always_ff @(posedge clk_i) begin
    if (!rst_ni) begin
      {key_q, data_q, crc_q, tim_q, busy_q, word_q, chr_q, bit_q, cnt_q} <= '0;
      tx_o <= 1'b1;
    end else begin
      tx_o <= busy_q ? frame[bit_q] : 1'b1;
      if (!busy_q) begin
        tim_q <= tim_q + 1'b1;
        if (key_i != key_q || tim_q == TimW'(PERIOD - 1)) begin
          key_q  <= key_i;
          data_q <= words_i;
          {crc_q, tim_q} <= '0;
          busy_q <= 1'b1;
        end
      end else if (cnt_q != CntW'(CLKS_PER_BIT - 1)) begin
        cnt_q <= cnt_q + 1'b1;
      end else begin
        cnt_q <= '0;
        bit_q <= (bit_q == 4'd9) ? '0 : bit_q + 1'b1;
        if (bit_q == 4'd9) begin
          crc_q <= is_crc ? {crc_q[11:0], 4'h0} : crc_step(crc_q, chr);
          if (!is_end) begin
            chr_q <= chr_q + 1'b1;
            if (!is_crc) data_q <= data_q << 4;
          end else begin
            chr_q  <= '0;
            word_q <= is_crc ? '0 : word_q + 1'b1;
            busy_q <= !is_crc;
          end
        end
      end
    end
  end

endmodule

`default_nettype wire
