# On a GateMateA1-EVB

The monitor from `rtl/`, unchanged, on the Olimex GateMateA1-EVB. `evb_top.sv` adds a
power-on reset and the polarity of the button and the LED. `report.sv` tells the PC, over the
same USB cable, what the outputs do. No drive is connected: this is for measuring the monitor.

**Not measured yet.** The expected values below come from the simulation. The pins come from
Olimex's KiCad files and are the same on Rev. A, B and C.

## Prepare the board

1. **Set the switch `CFG_SET1` to JTAG:** SW1 and SW2 on, SW3 and SW4 off. The table is
   printed on the underside of the board.
2. **Check that the jumper `VDD_NA_SEL1` is at 2V5.** Never bring 3.3 V to this header: the
   pins take 0.4 V more than their supply and no more. Set the logic analyser to 2.5 V.
3. **Close the E-stop loop:** a wire from pin 1 to pin 3 of `BANK_NA1`, one that you can pull.
   Take it off before you load any other design, which may drive pin 3.

| `BANK_NA1` | Signal | Meaning |
| --- | --- | --- |
| 1 | supply | 2.5 V, only for the E-stop loop |
| 2 | ground | for the probes |
| 3 | `estop_ni` | input, 1 = loop closed; 50 kOhm in the FPGA pull an open loop to 0 |
| 4 | `pump_o` | the output that would feed the charge pump |
| 5 | `torque_ok_o` | 1 = torque permitted; the LED `FPGA_LED1` shows the same |
| 6 | `uart_copy_o` | what the monitor receives from the PC |
| 7, 8 | `state_o[0]`, `[1]` | 0 tripped, 1 ready, 2 running |
| 9, 10, 11 | `fault_o[0]`, `[1]`, `[2]` | cause of the last trip |

The button `FPGA_BUT1` is the reset button.

## Build and load

```
make bit                                # build/evb.bit, half a minute
make load                               # into the FPGA over USB
```

The loader is not in `environment.yml`, because nothing else needs it. The rule lets you use
the board without `sudo`:

```
micromamba install -n fpga-safety-monitor -c conda-forge openfpgaloader
echo 'ATTRS{idVendor}=="1209", ATTRS{idProduct}=="c0ca", MODE="664", GROUP="plugdev", TAG+="uaccess"' \
  | sudo tee /etc/udev/rules.d/60-dirtyjtag.rules
sudo udevadm control --reload && sudo udevadm trigger
```

The loader cannot see whether the FPGA took the bitstream, but the board shows it: the green
`CFG_DONE_LED1` is on and the red `CFG_FAILED_LED1` is off. The design is gone after power-off
and after the button `FPGA_RST1`.

## Check it from the PC

```
make board-check
```

The PC plays the controller for two minutes, breaks the commands in the same ways as
`sim/test_faults.py`, and compares every answer. It asks for the button five times and for the
E-stop wire once. `RESULTS_JSON=results/board.json make board-check` also keeps the numbers.

`damaged_report_lines` may be above zero and says nothing about the monitor. The firmware on
the RP2040 passes on a few wrong bytes where its receive buffer of 4096 bytes wraps, at least
in the version of December 2026. The command of such a line is sent again.

## Measure it

`board/check.py --drive 800 200` keeps driving for as long as you like. Ctrl-C ends the
commands.

| What | Pins | Do | Expect |
| --- | --- | --- | --- |
| Pump output | 4 | drive | square wave, 10.000 kHz |
| Watchdog | 6, 5 | drive, then Ctrl-C | 5 falls 100.0 ms after the last stop bit on 6 |
| Envelope | 6, 5 | `--drive 1800 1200` | 5 falls as the last stop bit on 6 ends, within 0.1 us |
| Reset expires | 7 | press the button, send nothing | 7 is high for 5.000 s |
| E-stop | 3, 4, 5 | drive, then pull the wire | 4 goes low at once and stays low; 5 falls at the third clock edge, 200 to 300 ns later |
| Clock stops | 4, 5 | drive, then pull the jumper `CLK0_EN1` | no more edges on 4, whatever the level of 5 |
| Clock returns | 4, 5 | put it back while the commands go on | 4 runs again for up to 100 ms, then the watchdog trips |
| Loading | 4 | `make load` while the analyser records | no edges on 4 before the first start |

- **How fast pin 4 follows the E-stop** is the one number that the simulation cannot give: no
  clock is involved, only the delay of the FPGA. For a clean edge replace the wire by 1 kOhm
  and short pin 3 to pin 2. A pulled wire falls slowly, through the 50 kOhm.
- **For the last row put 10 kOhm from pin 4 to pin 2.** Without a design the pins of the FPGA
  float.
- **The clock that returns** is a limit of the design: see the main README.

## Clock speed

The design needs 10 MHz. nextpnr's worst case over five placement seeds:

| Core voltage, jumper `VDD_CORE_SET1` | Slowest to fastest |
| --- | --- |
| 0.9 V, open | 11.9 to 13.1 MHz |
| 1.0 V, at 1-2, Olimex's default | 18.0 to 18.5 MHz |
| 1.1 V, at 2-3 | 20.7 to 22.4 MHz |

`make bit` is timed for the first row, so its file suits every position. The slowest path runs
through the multiplier of the envelope. The design takes 1,791 of 40,960 LUT halves and 323
flip-flops.
