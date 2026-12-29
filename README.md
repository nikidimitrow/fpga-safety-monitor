# fpga-safety-monitor

[![verify](https://github.com/nikidimitrow/fpga-safety-monitor/actions/workflows/verify.yml/badge.svg)](https://github.com/nikidimitrow/fpga-safety-monitor/actions/workflows/verify.yml)

A small FPGA monitor that sits between a ROS 2 computer and the motor drives and
decides, every clock cycle, whether the motors may have torque. Its rules are proved
with SymbiYosys for every possible input, without a time bound, at the timer values
that go into the bitstream.

```
Linux, ROS 2                FPGA                                          drives
planner -> bridge --UART--> frame check -> envelope -> state machine ---> v, w setpoint
                                                         ^         |
                                          reset button --'         v
                                          E-stop loop -------> pump output -> charge pump -> STO
```

**Status.** Simulated, proved, and built for a board with a GateMate CCGM1A1, but not yet
measured on it. Not certified, and not a safety device on its own: see [Limits](#limits).

## Run it

```
tools/setup.sh                          # tools into their own environment, needs micromamba
micromamba activate fpga-safety-monitor
make prove                              # 6 minutes on two cores
make mutants                            # 14 minutes: 18 deliberate mistakes, all must be caught
make sim                                # 7 minutes: fault injection at the UART pin
make synth bit bench-bit crc            # two minutes; bit and bench-bit are for the board
make netlist-mutants                    # 21 minutes: 264 random netlist faults
```

The ROS 2 demo kills, freezes and hijacks real nodes while the RTL runs in real time
behind a serial port:

```
make sil                                # in the environment above
source /opt/ros/jazzy/setup.bash        # any shell with ROS 2 Jazzy and python3-serial
make demo                               # about 7 minutes
```

On an Olimex GateMateA1-EVB a PC plays the controller, breaks the commands and compares the
answers. [`board/README.md`](board/README.md) has the wiring, and what to measure with an
oscilloscope:

```
make load                               # needs openFPGALoader
make board-check                        # two minutes, asks for the button and the E-stop loop
```

The same board can also be the test bench of another one. It cuts the supply at a set
microsecond, makes sure that the 3.3 V are really gone, and counts:
[`bench/README.md`](bench/README.md).

## What is proved

| | Statement | Where |
| --- | --- | --- |
| P1 | An open E-stop loop kills the output with no clock edge involved. The trip is latched at the third clock edge, unless the loop has closed again before the first | `safety_core_props.svh` |
| P2 | Torque implies a fresh, valid frame within the last `WDT_CYCLES` cycles | |
| P3 | The command on the output passed the envelope; a fresh one that fails removes torque on the next edge | |
| P4 | After any loss of torque, and at power-up, only the button sequence re-arms | |
| P5 | Torque returns only on a fresh command for zero speed | |
| P6 | With nothing wrong, the button re-arms, a standstill frame starts, and good commands pass on the next edge | |
| P7 | With torque on, the pump pin switches every `PUMP_HALF` cycles; with torque off, the pin and the command are zero | |
| P8 | The fault code names the first cause of the trip and keeps it | |
| P9 | A reset that no start follows within `WAIT_CYCLES` cycles expires, and the button is needed again | |
| P0 | A reported frame is the last ten bytes on the wire. A clean one is missed only if a false start, `A5 51`, lies in the nine bytes before it, and never after silence or another good frame | `frame_check_props.svh` |
| E1 | The envelope equals three integer inequalities, for all 2^32 inputs | `envelope_props.svh` |

The one assumption is a power-on reset. Bytes, E-stop, button and later resets are free
in every cycle. The core is proved twice, by k-induction (z3) and by PDR (ABC). The
`top` task repeats the proof inside the synthesised top level, so the numbers that are
proved are the numbers that are built. The `zero` task repeats it with no reset at all,
from cleared registers.

P1 to P5 and P9 are the safety rules. A monitor that never enables the motors satisfies
all six, which is why P6 to P8 and the cover goals exist.

## The frame

Ten bytes, little endian, 1 Mbaud 8N1. `host/frame.py` is the reference encoder.

| Byte | Field | Catches |
| --- | --- | --- |
| 0 | `0xA5` | loss of framing |
| 1 | Data ID `0x51` | frames from another sender |
| 2, 3 | counter, `uint16` | repeated, lost or reordered frames |
| 4, 5 | `v`, `int16`, mm/s | |
| 6, 7 | `w`, `int16`, mrad/s | |
| 8, 9 | CRC-16/DNP over bytes 1 to 7 | corruption: every pattern of up to 5 flipped bits |

**The counter counts new commands, not transmissions.** A bridge that re-sends the last
command on a timer and counts its own frames hides a dead planner, and the monitor
cannot tell. `demo/bridge.py` shows both versions.

A CRC and a counter are not authentication. A forged frame inside the envelope is
accepted; the test `forged_but_legal` is there to say so.

## Parameters

| Parameter of `safety_monitor` | Default | Meaning |
| --- | --- | --- |
| `WDT_MS` | 100 | longest time between commands |
| `HOLD_MS` | 50 | how long the reset button is held |
| `WAIT_MS` | 5000 | how long the reset then waits for a start before it expires |
| `MAX_GAP` | 5 | largest step of the counter |
| `V_MAX`, `W_MAX` | 2000, 1500 | mm/s, mrad/s |
| `ALAT_MAX` | 1,500,000 | limit on `v * w` in um/s^2, so 1.5 m/s^2 |
| `PUMP_HZ` | 10,000 | frequency of the pump output |

The limits are examples. Real ones come out of the hazard analysis of a real machine.
After changing any of them, run `make prove` again: the proof is for the values it saw.

To monitor something other than a wheeled machine, replace `rtl/envelope.sv` and
`formal/envelope_props.svh`. Nothing else knows what the two numbers mean.

## Status outputs

For a display or a log, not for a safety function. `state_o` is 0 when tripped, 1 when the
reset is done and the start has not come yet, and 2 when torque is permitted. `fault_o`
names the first cause of the last trip:

| `fault_o` | Cause |
| --- | --- |
| 0 | power-up or `rst_ni`; nothing has tripped since |
| 1 | the E-stop loop opened |
| 2 | no fresh command within `WDT_MS` |
| 3 | a command outside the envelope |
| 4 | the state register held a value that does not exist |
| 5 | no start within `WAIT_MS` after a reset |

The code stays until the next trip, also while the machine runs, so read it together with
`state_o`. An E-stop loop that opens during a trip blocks the reset, but it does not change
the code.

## Wiring

- **The drives take `v_o` and `w_o` from the FPGA**, not from Linux. A monitor that only
  watches a copy of the command does not know which command was executed.
- **`pump_o` goes through a series capacitor into a charge pump** that energises the STO
  input. A stopped clock or a stuck pin gives no edges, and no edges means no torque.
  Do not wire `torque_ok_o` to anything that matters: it is a status level.
- **The E-stop loop is normally closed** and should also open the STO circuit directly.
  The FPGA is the second reader of that loop, not the only one.

## Results

Recorded on a two-core cloud machine; raw files and tool versions are in [`results/`](results/).

**ROS 2 Jazzy, real nodes, RTL in real time, 20 runs each.** Times run from the injection
to the clock edge that removes torque. When the host pauses, the simulated clock pauses with
it, so a time can come out too long, but never more than 1 ms too short.

| Injection | Fast DDS | CycloneDDS |
| --- | --- | --- |
| Planner killed (`kill -9`) | 20 of 20 stopped, 81.6 to 104.2 ms | 20 of 20 stopped, 83.4 to 103.9 ms |
| Planner frozen (`SIGSTOP`) | 20 of 20 stopped, 82.4 to 101.4 ms | 20 of 20 stopped, 82.3 to 101.8 ms |
| Bridge killed (`kill -9`) | 20 of 20 stopped, 83.1 to 101.8 ms | 20 of 20 stopped, 81.3 to 100.3 ms |
| Planner killed, bridge counts its own frames | 0 of 20 stopped in 5 s | 0 of 20 stopped in 5 s |
| Rogue node, 1.8 m/s with 1.2 rad/s | 20 of 20 stopped, 1.5 to 3.0 ms | 20 of 20 stopped, 1.3 to 7.8 ms |
| Rogue node, legal speeds | executed in 19 of 20 | executed in 20 of 20 |

The fourth row is a broken contract and the last one is the limit of any envelope: the
monitor cannot fix either. In the last row the watchdog also tripped 4 times on Fast DDS
and 0 times on CycloneDDS without any injected fault, because no new command arrived for
more than 100 ms around the time the extra node came or went. One run in the row above it,
on Fast DDS, had to be started a second time.

**Fault injection at the UART pin, shipped timers.** The heartbeat column is
`sim/heartbeat_only.sv` on the same wire.

| Fault | Heartbeat watchdog | This monitor |
| --- | --- | --- |
| Link goes silent | off after 100.0 ms | off after 100.0 ms |
| Last frame repeated forever | still on after 2.1 s | off after 100.0 ms |
| 1.8 m/s with 1.2 rad/s | still on | off before the last stop bit ends |
| 50,000 random bytes before the start | turns torque on | torque stays off |
| Reset pressed, no standstill command follows | not covered | reset expires after 5.000 s |
| Each of 80 frame bits flipped once | not noticed | none accepted, torque stays on |
| Stray `0xA5` bytes right before a frame | not noticed | frame accepted |
| E-stop loop opens | not covered | pin low with no clock edge, latched after 3 |
| Clock drops to half speed | still on | off after 200.0 ms |
| Clock stops | level stays on | no edges |

**Deliberate mistakes, 18.** Missed by a bounded check of the first 80 cycles at the real
timers: 12. By 60 cycles with shortened timers: 1, a 16-bit watchdog counter that never
reaches 999,999. By the proof: 0. The proof catches a mistake by no longer closing, and for
6 of the 18 all it names is a helper invariant: the design no longer matches the reference
model, which is not yet a broken rule. Five of those six break a rule in a bounded check.
For the 16-bit counter it takes `make sim`, where `link_goes_silent` fails.

**Random netlist faults, 264.** With 246 of them the proof no longer closes. Two of those
ran out of the 400 seconds that the script allows; with a longer limit both fail, after 874
and 973 seconds. Of the other 18, 16 are proved to have the same outputs. The remaining 2
change `last_seq_q` after a trip and `data_q` between frames; both are overwritten before
they are read.

**GateMate CCGM1A1.** 1,377 of 40,960 LUT halves, 242 flip-flops, one clock buffer. Timing
is met at the 10 MHz needed. nextpnr's summary says 35 to 38 MHz over five placement seeds,
but do not count on it: for this netlist its critical path leaves out the multiplier of the
envelope. The version for the board has that path in the report and reaches 21 to 22 MHz at
the same core voltage. Pins other than the clock are not assigned here; `board/` has them.

## Limits

- **One FPGA is one channel.** Upsets and broken pins inside it are outside the proof. A
  safety-rated version needs a second channel or diagnostics.
- **The proof is about the RTL.** The tools that turn it into a bitstream are not qualified.
- **STO is not a brake.** The machine coasts, and on a slope it rolls.
- **The link to the drives is not finished.** `v_o` and `w_o` leave on 32 parallel pins with
  no strobe and no checksum. A drive with its own clock can read half of one command and
  half of the next, and no proof here covers that. A bus interface belongs in this place.
- **A slow clock stops the machine late.** A few percent off, the UART can no longer read
  the computer and the watchdog trips, but it counts the same slow clock: 200 ms instead of
  100 at half the speed, with the pump still running at 5 kHz. The charge pump has to drop
  out at a frequency that fits the reaction time you need.
- **A clock that stops and comes back is not a trip.** While it stands still there are no
  pump edges, so no torque. Then the monitor goes on where it was, and nobody has pressed the
  button: after half a second without a clock the pump ran for another 90 ms until the
  watchdog tripped, and after 30 ms nothing tripped at all. If that matters, the restart
  interlock has to sit behind the charge pump.
- **Each command is judged on its own.** Acceleration has no limit: from +2 m/s to -2 m/s in
  one frame is accepted, so the drives have to ramp.
- **It checks the command, not the motion.** If a drive disobeys, the monitor does not know.
- **Legal is not the same as right.** A command inside the envelope can still drive into a
  wall. Obstacle detection is a different safety function.

## Files

```
rtl/      the design; safety_core.sv is the part that decides
formal/   properties, SymbiYosys tasks, both mutation scripts
sim/      cocotb fault injection, with a plain heartbeat watchdog for comparison
demo/     real ROS 2 nodes against the RTL in real time
board/    the version for a GateMateA1-EVB, and the script that checks it from a PC
bench/    the same board as a test bench for another one: supply, reset, sign of life
host/     reference encoder for the frame
syn/      GateMate constraints for `make synth`
tools/    environment setup, CRC comparison
results/  raw output of the runs quoted above
```

Apache-2.0.
