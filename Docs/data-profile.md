# Data profile (Phase 1)

Generated 2026-11-27 20:33 UTC by `opendrivedb inspect`. Aggregate counts only: no participant IDs, coordinates, addresses, frames or raw values (BUILD-SPEC §8 Phase 1).

## Video

| Measure | Value |
|---|---|
| files | 1384778 |
| terabytes | 93.77 |
| participant_folders | 257 |
| files_per_folder | {'min': 2, 'median': 4346, 'max': 22402} |
| extensions | {'.asf': 1384778} |
| channels | {'0': 692420, '1': 692358} |
| clip_moments | 695336 |
| moments_with_both_cameras | 665933 |
| moments_one_camera_only | 29403 |
| zero_byte | 249 |
| stub_lt_1MB | 23509 |
| unrecognised_name | 0 |
| implausible_date | 9040 |
| plausible_window | 2018-01-01..2026-12-31 |
| size_MB_quantiles | {'p05': 5.0, 'p25': 26.0, 'p50': 64.2, 'p75': 124.1, 'p95': 126.7} |

Clips per folder year (device clock; years outside the plausible window are RTC resets):

| Year | Files |
|---|---|
| 1970 | 4 |
| 2000 | 14 |
| 2001 | 10 |
| 2002 | 224 |
| 2003 | 34 |
| 2004 | 90 |
| 2007 | 4 |
| 2009 | 8 |
| 2010 | 12 |
| 2011 | 4 |
| 2012 | 24 |
| 2013 | 1796 |
| 2014 | 5614 |
| 2015 | 1086 |
| 2016 | 10 |
| 2017 | 4 |
| 2018 | 8414 |
| 2019 | 4388 |
| 2020 | 24 |
| 2021 | 40454 |
| 2022 | 180912 |
| 2023 | 310486 |
| 2024 | 431402 |
| 2025 | 399652 |
| 2026 | 6 |
| 2027 | 6 |
| 2028 | 8 |
| 2029 | 4 |
| 2030 | 6 |
| 2032 | 20 |
| 2033 | 48 |
| 2034 | 4 |
| 2036 | 6 |

## Trip-level telemetry

| Measure | Value |
|---|---|
| trips | 170427 |
| unique_trip_ids | 170427 |
| devices | 300 |
| device_prefixes | {'TMU': 297, 'SCV': 3} |
| date_range | ['2021-05-01', '2026-01-11'] |
| trips_per_device | {'min': 1, 'median': 358, 'max': 3698} |
| excluded_trips | 0 |
| duration_min_quantiles | {'p05': 3.9, 'p50': 17.2, 'p95': 168.0} |
| distance_mi_quantiles | {'p05': 1.0, 'p50': 6.4, 'p95': 36.9} |
| coverage | {'rpm': 0.999, 'engine_load': 0.976, 'fuel_level': 0.809, 'coolant_temp': 0.162, 'intake_temp': 0.169, 'ambient_temp': 0.715, 'battery_voltage': 0.999, 'accel_x': 0.766} |
| endpoint_coverage | 0.998 |

| File | Rows | Columns |
|---|---|---|
| in_vehicle_trip_level_all_sensors.parquet | 170427 | 159 |
| trip_sensor_acc_gyro_acc_xyz.parquet | 156002 | 46 |
| trip_sensor_obd_ambiant_air_temp.parquet | 147068 | 10 |
| trip_sensor_obd_bat.parquet | 206135 | 16 |
| trip_sensor_obd_coolant_temp.parquet | 33094 | 10 |
| trip_sensor_obd_engine_load.parquet | 201231 | 10 |
| trip_sensor_obd_fuel_level.parquet | 164540 | 10 |
| trip_sensor_obd_intake_temp.parquet | 34614 | 10 |
| trip_sensor_obd_rpm.parquet | 206160 | 10 |
| valid_trip_master.parquet | 170427 | 45 |
