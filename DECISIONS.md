# Decisions

## The visit

    I would send the technician to S03, Valley Library. Its temperature record has four isolated error readings and an 80-hour flatline at 6.5 °C. The latest isolated temperature error was on April 8, although the April 9 volunteer note said the station looked fine. That makes an intermittent sensor or connection problem plausible.

    In the hour, I would ask the technician to inspect the probe wiring, connector and logger terminals; compare the probe with a reference thermometer inside the shield; and replace the probe or cable if the readings remain unstable. S07 is my runner-up because its wind readings changed after an anemometer replacement. I would first ask its volunteer to identify the model and calibration details; S03’s repeated temperature faults need a physical check.

## My least certain call

    I am least certain about keeping S04’s daytime temperature readings from March 20 onward. Sunny daytime residuals shifted from +0.67 °C to +2.84 °C compared with peers, while nighttime residuals stayed similar. The timing follows the fence and post repainting, but that does not prove the repainting caused the difference; local conditions could also explain it.

    A useful way to settle this would be a side-by-side comparison with a calibrated reference thermometer at S04 during sunny, calm conditions, alongside an inspection of the shield and nearby surfaces.

## Where an AI tool was wrong

    An early checker version included March 28 in S04’s suspected rain-gauge clog period. Comparing daily rainfall across the stations showed March 28 was dry across the network, so that date did not belong in the flag. The final period starts March 29.

    The S04 suspected rain-gauge clog flag runs from March 29, 2025, through April 2, 2025, at 04:20 UTC.

## Next year
    For 500 stations, I would automate clear checks such as malformed timestamps, missing intervals, identical duplicate rows and out-of-range readings. I would send conflicting duplicate timestamps, uncertain peer comparisons and possible calibration changes for human review.

    For S08’s identical duplicate records, I would retain one row per timestamp and remove only the extra copies.

## By hand

    At S04, 1° of longitude corresponds to 4 minutes of solar time.

    Longitude correction: −105.146° × 4 min/degree = −420.584 min.
    Since S04 is west of Greenwich, this makes solar noon about 420.6 minutes later in UTC.

    Equation of time for 20 March 2025: about −7.4 min.
    Source: NOAA Global Monitoring Laboratory solar-position equations.

    Estimated UTC solar noon:
    12:00 + 420.584 min − (−7.4 min)
    ≈ 19:08 UTC

    This estimate helps check whether the timing of the `ghi_wm2` peak is consistent with the station’s location and UTC timestamps.