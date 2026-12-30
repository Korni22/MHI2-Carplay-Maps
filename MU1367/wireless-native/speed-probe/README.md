# Speed probe (MU1367 / 791, CarPlay Maps v1.7.3)

A read-only test tool. It logs the vehicle speed that the HMI already receives, to answer two questions before
anything sends speed to the phone: does the car fill `realVehicleSpeed`, and how often do new values arrive?

It adds one JAR for **one HMI start at a time**. It asks the car for nothing new, sends nothing and stores no position
or phone data. Not vehicle-tested yet.

## How it works

- The factory `AslTargetSystemVehicleStates` subscribes to `DSICarVehicleStates` attribute 14
  (`DynamicVehicleInfoHighFrequent`) as soon as that service registers, without a condition on equipment. The probe adds
  no subscription.
- `SpeedProbePatch.java` puts one call at the start of `DSICarVehicleStatesDispatcher.updateDynamicVehicleInfoHighFrequent`,
  inside its own `catch (Throwable)`. The factory code after it is unchanged. The factory class is pinned by SHA-256.
- `SpeedProbe.java` copies the numbers into a fixed buffer. A daemon thread writes `/ramdisk/speed-probe/speed.csv` and
  `status.txt` about once a second. It stops at 1 MB (the RAM disk is about 20 MB and had 3.5 MB free on a real unit)
  or after 20 failed writes in a row. 1 MB holds about 12,000 rows: 20 minutes at 10 rows a second.
- `speed-probe.sh` puts a marked block in `lsd.sh`, before the only J9 launch. When the flag `/mnt/persist/speed-probe.arm`
  exists, the block removes it first and adds the JAR only once the flag is gone. Any later start is a normal one, also
  after a failed HMI start.

Columns: `seq` counts every callback, so a gap is a dropped row. `t_ms` is the HMI's monotonic clock (-1 without it),
`wall_ms` the system time, which can jump. `valid` is raw: 1 is valid, and bit 0x80 marks the first answer to a new
subscription. Unit 0 is km/h, 1 is mph. Speeds of 655 and more are special bus values, not speeds.

## Build

Needs a JDK (8 to 21), `asm-9.7.jar` from Maven Central (checksum pinned) and the converted K4525 HMI JAR. The HMI JAR, the
built JAR and everything else made from firmware stay out of Git.

```sh
python3 build.py --java-home "$JDK" --stock-jar lsd.jar --asm asm-9.7.jar --output out
OUT=out JAVA_HOME="$JDK" STOCK_JAR=lsd.jar LSD_SH=merged-lsd.sh python3 tests/test-host.py
```

`LSD_SH` is the K4525 `lsd.sh` after v1.7.3's `merge-openwl.sh lsd`. Without it the tests use a small synthetic file.

## In the car

Park first. The Mac must be on the car's hotspot. Set `MIB_HOST` to an ssh alias or address, and `MIB_KEY` if needed.

1. `./probe.sh out install`, then `./probe.sh out arm`.
2. Restart the unit (hold the power knob for about 10 s). Check that screen, radio and CarPlay are normal.
3. `./probe.sh out status` must show `THIS_START_probe=on` and, once data arrives, `LOG written=` with a growing number.
4. Drive for 10 to 15 minutes: standstill, slow, steady and changing speed.
5. **Before the unit restarts or sleeps:** `./probe.sh out logs`. The log is on the RAM disk and is lost with it.
   This saves the CSV in `logs/` and prints the summary of `analyze.py`.
6. `./probe.sh out uninstall`, then restart once more.

`probe=on` with `LOG none` means the JAR was offered to J9 but no callback arrived.

## Recovery

- **HMI does not start or looks wrong:** restart the unit. The flag is already gone, so that start is without the probe.
- **Uninstall before any update or removal of the wireless layer.** The v1.7.3 controller checks `lsd.sh` and refuses
  while the probe's block is in it.
- `uninstall` restores the saved original byte for byte, but only when `lsd.sh` is exactly the file the probe wrote.
  Otherwise it changes nothing in `lsd.sh`, removes the flag and says so. The original is then still in
  `/mnt/app/carplay-mu1367-speed-probe/original`.

## What the offline tests cannot show

They run the factory dispatcher and the probe on a desktop JVM, and the script in a fake root with the Mac's `ksh`. The
unit's J9, its older `ksh`, the load on the HMI and real vehicle data are only tested in the car.
