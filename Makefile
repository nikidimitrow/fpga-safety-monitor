# SPDX-License-Identifier: Apache-2.0
RTL := rtl/safety_monitor.sv rtl/uart_rx.sv rtl/safety_core.sv rtl/frame_check.sv rtl/envelope.sv
BOARD := board/evb_top.sv board/report.sv
BENCH := bench/bench_top.sv bench/power_bench.sv bench/bench_report.sv rtl/uart_rx.sv rtl/frame_check.sv
SBY ?= sby
NEXTPNR ?= yowasp-nextpnr-himbaechel-gatemate
GMPACK ?= yowasp-gmpack

.PHONY: all lint prove mutants netlist-mutants sim synth crc sil demo bit load board-check \
        bench-bit bench-load bench-model bench-try clean

all: lint prove mutants sim synth bit bench-bit bench-try crc

lint:                 ## Verilator with every warning on, and Icarus as a second opinion
	verilator --lint-only -Wall --top-module safety_monitor $(RTL)
	iverilog -g2012 -Wall -o /dev/null -s safety_monitor $(RTL)
	verilator --lint-only -Wall --top-module evb_top $(RTL) $(BOARD)
	iverilog -g2012 -Wall -o /dev/null -s evb_top $(RTL) $(BOARD)
	verilator --lint-only -Wall --top-module bench_top $(BENCH)
	iverilog -g2012 -Wall -o /dev/null -s bench_top $(BENCH)
	$(CC) -Wall -Wextra -Werror -fsyntax-only bench/heartbeat.c

prove:                ## every property, no time bound, shipped parameters
	cd formal && $(SBY) -f monitor.sby && $(SBY) -f bench.sby

mutants:              ## 18 deliberate mistakes, and 13 in bench/; every one must be caught
	cd formal && python3 mutants.py && python3 mutants.py --bench

netlist-mutants:      ## 264 random netlist faults (long)
	cd formal && python3 netlist_mutants.py

sim:                  ## fault injection at the UART pin, shipped timers; tests of board/ and bench/
	python3 sim/run.py

synth: build          ## GateMate CCGM1A1: resources and clock speed
	yosys -ql build/yosys.log -p "read_verilog -sv $(RTL); synth_gatemate -top safety_monitor -luttree -nomx8 -json build/monitor.json"
	cp syn/evb.ccf build/ && cd build && $(NEXTPNR) --device CCGM1A1 --json monitor.json --vopt ccf=evb.ccf \
	  --vopt out=monitor.txt --vopt allow-unconstrained --freq 10 --router router2 --seed 1 > pnr.log 2>&1
	@grep -E 'CPE_LT:|CPE_FF:' build/pnr.log; grep 'Max frequency' build/pnr.log | tail -1

crc: build            ## damaged frames that each CRC polynomial lets through
	$(CC) -O3 -Wall -Wextra -o build/crc_distance tools/crc_distance.c && build/crc_distance

sil: build            ## the RTL behind a serial port, in real time
	verilator --cc --exe --build -O3 -Wno-fatal -CFLAGS "-O3 -std=c++17" --top-module safety_monitor \
	  -GCLK_HZ=1000000 -GBAUD=100000 -GPUMP_HZ=1000 --Mdir build/sil -o ../fpga_sil $(RTL) demo/fpga_sil.cpp

demo:                 ## kill real ROS 2 nodes; needs `make sil` and a sourced ROS 2 environment
	python3 demo/run_demo.py

# Folder and top level, sources, name in build/. Timed for the lowest core voltage, so any
# position of VDD_CORE_SET1 will do. Without no-cpe-cp this nextpnr crashes after the routing
# for some seeds.
define bitstream
	yosys -ql build/$(3)_yosys.log -p "read_verilog -sv $(2); synth_gatemate -top $(notdir $(1)) -luttree -nomx8 -json build/$(3).json"
	cp $(1).ccf build/ && cd build && $(NEXTPNR) --device CCGM1A1 --json $(3).json --vopt ccf=$(notdir $(1)).ccf \
	  --vopt out=$(3).txt --vopt fpga_mode=1 --vopt no-cpe-cp --freq 10 --router router2 --seed 1 > $(3)_pnr.log 2>&1
	cd build && $(GMPACK) $(3).txt $(3).bit
	@grep -E 'CPE_LT:|CPE_FF:' build/$(3)_pnr.log; grep 'Max frequency' build/$(3)_pnr.log | tail -1; ls -l build/$(3).bit
endef

bit: build            ## bitstream for the Olimex GateMateA1-EVB: build/evb.bit
	$(call bitstream,board/evb_top,$(RTL) $(BOARD),evb)

load:                 ## into the FPGA over USB, until power-off; needs `make bit` and openFPGALoader
	openFPGALoader -b olimex_gatemateevb build/evb.bit

bench-bit: build      ## the same FPGA board as a test bench for another board: build/bench.bit
	$(call bitstream,bench/bench_top,$(BENCH),bench)

bench-load:           ## see bench/README.md; needs `make bench-bit` and openFPGALoader
	openFPGALoader -b olimex_gatemateevb build/bench.bit

bench-model: build    ## the test bench and a model of a board, behind a serial port
	$(CC) -O2 -Wall -Wextra -Werror -o build/heartbeat bench/heartbeat.c
	verilator --cc --exe --build -O3 -Wno-fatal -CFLAGS "-O3 -std=c++17" --top-module bench_top \
	  -GCLK_HZ=2000000 -GBAUD=200000 --Mdir build/model -o ../bench_model $(BENCH) bench/model.cpp

bench-try: bench-model ## bench.py against that model: cuts, dips, and a series that has to fail
	python3 sim/try_bench.py

board-check:          ## a PC plays the controller and checks the board; see board/README.md
	python3 board/check.py

build:
	mkdir -p build

clean:
	rm -rf build formal/monitor formal/monitor_* formal/bench formal/bench_* sim/__pycache__ \
	  host/__pycache__ bench/__pycache__
