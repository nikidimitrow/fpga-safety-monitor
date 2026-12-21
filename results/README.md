# Raw results

Every number in the main README comes from these files. They were recorded on
21 December 2026 on a two-core cloud machine (Xeon at 2.3 GHz, Linux 6.18, no real-time
kernel) with Yosys 0.72, SymbiYosys b21f778, Z3 5.5.0, Verilator 5.054, cocotb 2.1.0,
nextpnr 0.11.1 and ROS 2 Jazzy.

| File | Made by | What it holds |
| --- | --- | --- |
| `mutants.txt` | `make mutants` | 16 deliberate mistakes against three kinds of check |
| `netlist_mutants.txt` | `make netlist-mutants` | 264 random netlist faults, and a verdict on every survivor |
| `fault_injection.json` | `RESULTS_JSON=... make sim` | reaction times at the UART pin |
| `ros2_demo_fastdds.json` | `RESULTS_JSON=... make demo` | 6 scenarios, 20 runs each, default middleware |
| `ros2_demo_cyclonedds.json` | the same with `RMW_IMPLEMENTATION=rmw_cyclonedds_cpp` | |
| `crc_distance.txt` | `make crc` | undetected error patterns per polynomial |

Delays in the ROS 2 files are measured from the `kill` (or from the moment before the
rogue node publishes) to the clock edge on which the RTL removes torque. A negative
delay means that the monitor had tripped before the injection.
