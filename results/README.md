# Raw results

Every number in the main README comes from these files. They were recorded on
22 December 2026 on a two-core cloud machine (Xeon at 2.3 GHz, Linux 6.18, no real-time
kernel) with Yosys 0.72, SymbiYosys b21f778, Z3 5.5.0, Verilator 5.054, cocotb 2.1.0,
nextpnr 0.11.1 and ROS 2 Jazzy from RoboStack (rclpy 7.1.13, rmw_fastrtps_cpp 8.4.5,
rmw_cyclonedds_cpp 2.2.4), with `ROS_LOCALHOST_ONLY=1`. On 28 December
`fault_injection.json` was recorded again with one test more; its other numbers did not change.
`bench_mutants.txt` is of 29 December.

| File | Made by | What it holds |
| --- | --- | --- |
| `mutants.txt` | `make mutants` | 18 deliberate mistakes against three kinds of check |
| `bench_mutants.txt` | `make mutants` | 13 more in `bench/power_bench.sv` |
| `netlist_mutants.txt` | `make netlist-mutants` | 264 random netlist faults, and a verdict on every survivor |
| `fault_injection.json` | `RESULTS_JSON=... make sim` | reaction times at the UART pin |
| `ros2_demo_fastdds.json` | `RESULTS_JSON=... make demo` | 6 scenarios, 20 runs each, default middleware |
| `ros2_demo_cyclonedds.json` | the same with `RMW_IMPLEMENTATION=rmw_cyclonedds_cpp` | |
| `crc_distance.txt` | `make crc` | undetected error patterns per polynomial |

Delays in the ROS 2 files are measured from the `kill` (or from the moment before the
rogue node publishes) to the clock edge on which the RTL removes torque. A negative
delay means that the monitor had tripped before the injection. `worst_pause_ms` is the
longest time for which the machine, and with it the simulated clock, stood still.
