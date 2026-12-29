# A test bench for another board

The same GateMateA1-EVB with another bitstream. It switches the 5 V of a board under test,
watches its 3.3 V and one of its serial ports, counts and measures. `bench.py` on the PC sends
the commands. The wiring below is for the Olimex iMX8MP-SOM-EVB and the image in
[imx8mp-cra-yocto](https://github.com/nikidimitrow/imx8mp-cra-yocto).

**Not wired to a board yet.** It is proved, simulated and built, and `bench.py` has made a
thousand cuts with a [model](#without-hardware) in place of the board. The pins come from
Olimex's KiCad files (iMX8MP-SOM-EVB Rev. B).

A switch and a script can cut the power too. What this adds:

- **The moment is exact.** Set before the start, the cut comes so many microseconds after
  switching on. The moment that killed a board can be tried again.
- **A cut is a real one.** It counts only if the 3.3 V came and then stayed away for half a
  second, and until then the supply does not return. A board that lives on through another
  cable stops the test instead of passing it. HDMI can do that here: its 5 V pin and the 5 V of
  the board are joined by nothing but a fuse.
- **The count is right.** Every command has a number and is carried out once, and the counters
  are in the FPGA. A campaign that was interrupted goes on where it was.

It does not read the console, and it is no framework for tests: see [Labgrid](#labgrid).

## Parts

| Part | For |
| --- | --- |
| High-side switch, 5 V and 3 A, that 2.5 V can turn on; for example Pololu 2810 | the supply |
| Lead with a plug for `PWR_J1`; for example Olimex PWR-CABLE | the supply |
| 100 Ohm, 1 W | empties the 5 V after a cut |
| 2 x 4.7 kOhm, 3 x 10 kOhm | two dividers, one pull-down |
| NPN transistor such as BC547, 2 x 10 kOhm | the reset, if you want it |

**No module that switches the ground.** Many small MOSFET boards do. The grounds of the two
boards are joined, here and through the PC, so the current would only take another way.

## Wiring

```
adapter 5 V + ---- VIN  switch  VOUT ---+---- + plug of PWR_J1
                         ON             |
13 power_o --+-----------+           100 Ohm
          10 kOhm                       |
2 ground ----+---- GND of the switch ---+---- - plug of PWR_J1, - adapter, EXT1 pin 2

EXT1 pin 3, VDD_3V3 --------- 4.7 kOhm --+-- 15 rail_i
                                         +-- 10 kOhm -- ground
UEXT1 pin 3, TXD of UART3 --- 4.7 kOhm --+-- 16 frames_i
                                         +-- 10 kOhm -- ground

14 reset_o --+-- 10 kOhm -- base     collector -- RST1, the pad that is not ground
          10 kOhm                    emitter ---- ground
             +-- ground
```

The numbers on the FPGA side are pins of `BANK_NA1`. The monitor in `board/` uses 3 to 11, so
both can stay wired, whichever is loaded.

- **Power the FPGA board from the PC**, never from the board under test.
- **The slide switch on a Pololu 2810 has to be off**, or `ON` does nothing.
- **Leave out none of the 10 kOhm.** Without a design the pins of the FPGA float, and the one
  at pin 13 keeps the board off. The other two bring 3.3 V down to 2.2 V, and these pins
  take no more than 2.9 V.
- **The 100 Ohm matter.** Once its regulators are off, little more than an LED empties the
  200 uF at the 5 V input of the board. The resistor does it in about 0.1 s.
- **No flat cable from UEXT to UEXT.** Pin 1 would join the 3.3 V of both boards. Two or three
  short wires do: behind 4.7 kOhm, 1 Mbaud does not take a long one.

With these dividers the FPGA sees the 3.3 V come at about 2.5 V and go at about 1.4 V.

## First start

1. `make bench-bit`, then `make bench-load`. The jumpers, `VDD_NA_SEL1` at 2V5 among them, and
   the loader are in [`board/README.md`](../board/README.md).
2. `bench/bench.py status` says that the supply is off.
3. Without the board under test: `bench/bench.py on`. It says that the 3.3 V do not come, which
   is right. Check 5 V and the polarity at the plug, then `bench/bench.py off`.
4. Plug it in. After `on`, `status` shows how long the 3.3 V took. At pin 15 there are about
   2.1 V.
5. With an oscilloscope on pin 13 and on `EXT1` pin 1: how long the switch takes to open, and
   that the 5 V are gone long before the half second is over. Dips shorter than the first time
   mean nothing.

## Commands

```
bench/bench.py on                       # returns when the board has its 3.3 V
bench/bench.py off                      # returns when it has really been without power
bench/bench.py cut 12.5                 # off 12.500000 s after switching on; set it before
bench/bench.py cut 12.5 --dip 3         # and on again after 3.000 ms
bench/bench.py reset 100                # hold the reset button for 100 ms
bench/bench.py status
```

## A sign of life

After each cut a campaign wants to see that the board has started again. Either

- the board sends the monitor's ten-byte frames on UART3. `heartbeat.c`, built into its image,
  does that every 20 ms: `heartbeat /dev/ttymxc2`. The FPGA then also knows the longest
  silence, which decides whether 100 ms, as in the monitor, are enough for this Linux; or
- nothing changes on the board and a command on the PC decides:
  `--alive 'ping -c 1 -W 1 ADDRESS'`.

## Campaigns

```
# while it starts: the cut comes 0.1 to 15 s after switching on
bench/bench.py campaign 1000 --log start.jsonl --window 0.1 15

# seven interrupted starts in a row, as when the mains flicker
bench/bench.py campaign 1400 --log series.jsonl --window 3 10 --burst 7

# during an update: 0 to 30 s after the command
bench/bench.py campaign 1000 --log update.jsonl --during run --window 0 30 \
    --start 'ssh root@ADDRESS rauc install /data/update.raucb'

# short breaks of 0.1 to 50 ms
bench/bench.py campaign 1000 --log dips.jsonl --during run --window 0 5 --dip 0.1 50
```

The moments are random and evenly spread, and the same for the same `--seed`. If there is no
sign of life within `--limit` seconds, 120 if not given, the campaign ends and leaves the
supply on, so that you find the board as it is. Started again with the same `--log`, it goes on.

One line per cut in the log: `after_s` as drawn, `on_for_s` as the FPGA measured it, `dip_ms`,
`rail_down_ms` from the cut to the end of the 3.3 V, `boot_s` from switching on to the sign of
life, and from the frames `last_message` and `longest_silence_ms` before the cut. The message is
two numbers that the board may choose: `heartbeat /dev/ttymxc2 /run/phase` sends what is in the
file, for example the step of an update and its percentage.

**1000 cuts without a failure** mean with 95 % confidence that fewer than 0.30 % of such cuts
stop the board. *Such* cuts: evenly spread over that window. A write to the environment of
U-Boot that takes 10 ms is hit once in 3000 cuts by a window of 30 s. Find it on the console
first, then give it a narrow window and a campaign of its own.

**The series matter for A/B updates.** A boot loader gives each slot a few attempts, and a
complete start gives them back. A campaign that lets the board come up after every cut never
uses them up. `--burst` does, if it is at least as long as the attempts of both slots together
and the window begins after the boot loader has counted the attempt.

## Without hardware

`make bench-model` compiles the design and puts a model of a board behind it, which is up after a
quarter of a second and whose boot loader gives up after six interrupted starts:

```
build/bench_model 6                     # prints the name of its serial port
bench/bench.py --port PORT campaign 20 --log one.jsonl --window 0.05 0.25
bench/bench.py --port PORT campaign 20 --log series.jsonl --window 0.05 0.25 --burst 7
```

The first campaign passes, the second one ends with a dead board. `make bench-try` checks
`bench.py` this way.

## Labgrid

```yaml
targets:
  main:
    drivers:
      ExternalPowerDriver:
        cmd_on: /path/to/bench/bench.py on
        cmd_off: /path/to/bench/bench.py off
        delay: 0.0                      # off already waits for as long as it takes
```

## What is proved

Of `power_bench.sv`, for any commands, any 3.3 V and any frames, without a time bound, at
10 MHz and with the half second (`make prove`):

| | Statement |
| --- | --- |
| B1 | The supply comes on only after a new ON, or at the end of a dip |
| B2 | Except after a dip it comes on only after half a second without a break with the supply off and the 3.3 V down |
| B3 | It goes off only after an OFF or at the set time, which is exact to the clock cycle |
| B4 | A dip is exactly as long as set, unless an OFF makes it a cut |
| B5 | The counters agree with an observer who sees only the pins |
| B6 | Nothing else holds the supply back |
| B7 | The reported time of a cut is the true one |
| B8 | The report names the last command and tells the truth about the pins |

Thirteen deliberate mistakes in it are all caught (`make mutants`), one of them only by the
proof: a clock that starts again at zero after 268 seconds. The other times in the report, the
serial line and the whole of `bench_top.sv` are tested in `sim/test_bench.py`.

## Limits

- **It switches 5 V on and off, and nothing in between.** How fast the 5 V fall is up to the
  board and the resistor. A supply that sags to 4 V and stays there is another test.
- **Times count to 268 seconds.** Later cuts work, but `on_for_s` stops there. They are as good
  as the 10 MHz oscillator of the FPGA board.
- **A frame says that one program runs,** not that the board does what it should.
