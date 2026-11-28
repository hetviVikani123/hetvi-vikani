Full name: Vikani Hetvi Sanjaybhai

Email: vikanihetvi@gmail.com

Video:  https://drive.google.com/file/d/1gTJm78cC0HTGSZ_eWdagsDGlj0HLNAuW/view?usp=sharing

Run: python checker.py "E:\Hetvi-Vikani"

# Ridgeline Weather Data Checker

## What it does

Reads an extracted Ridgeline-format data pack and writes `flags.csv` in the current working directory. It does not edit the source data.

## Checks

- Checks required station metadata and parses logger timestamps and GPS NMEA records.
- Compares logger time with GPS UTC, flags sustained clock offsets, and uses verified offsets when aligning records.
- Finds missing 10-minute intervals and duplicate timestamps, distinguishing identical rows from conflicting rows.
- Compares GPS coordinates and elevation with station metadata.
- Flags out-of-range sensor values, invalid rain amounts, temperature sentinel spikes, and prolonged sensor flatlines.
- Checks for nighttime sunlight readings and humidity that is stuck or saturated.
- Compares stations to flag pressure offsets, wind-speed scale shifts, and possible daytime temperature drift.
- Flags large rain readings during dry conditions and zero rainfall during widespread peer rain.

## Output

`flags.csv` contains one row per flag, with the station, channel, time range, issue, action, and evidence note.

## How to run

Use Python 3.7 or later. The checker uses Python’s standard library; no extra packages are required.

Run the command on line 4 from the repository folder, replacing the example path with the location of your extracted pack. The data pack is not included in this repository.

## What I did not get to

- Confirm the S02 pressure-board calibration or S07 replacement-anemometer calibration; their affected readings are excluded.
- Verify S05’s street address and resolve its GPS-coordinate discrepancy.
- Confirm the cause of S04’s possible daytime temperature warm bias.
- The checker flags data-quality issues; it does not produce a corrected weather dataset or confirm hardware faults remotely.
