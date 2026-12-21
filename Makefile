# SPDX-License-Identifier: Apache-2.0
RTL := rtl/safety_monitor.sv rtl/uart_rx.sv rtl/safety_core.sv rtl/frame_check.sv rtl/envelope.sv
SBY ?= sby
NEXTPNR ?= yowasp-nextpnr-himbaechel-gatemate

.PHONY: all lint prove mutants netlist-mutants sim synth crc sil demo clean

all: lint prove mutants sim synth crc

lint:                 ## Verilator with every warning on, and Icarus as a second opinion
	verilator --lint-only -Wall --top-module safety_monitor $(RTL)
	iverilog -g2012 -Wall -o /dev/null -s safety_monitor $(RTL)

prove:                ## every property, no time bound, shipped parameters
	cd formal && $(SBY) -f monitor.sby

mutants:              ## 16 deliberate mistakes; every one must be caught
	cd formal && python3 mutants.py

netlist-mutants:      ## 264 random netlist faults (long)
	cd formal && python3 netlist_mutants.py

sim:                  ## fault injection at the UART pin, shipped timers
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

build:
	mkdir -p build

clean:
	rm -rf build formal/monitor formal/monitor_* sim/__pycache__ host/__pycache__
