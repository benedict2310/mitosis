`/work/logs.py` turns the log files of a weather station into text. It reads version 1, but the station now writes version 2, and nobody has a description of that. Its tests in `/work/test_logs.py` fail. Make `logs.py` read version 2 as well.

`test_a.log` and `test_b.log` are version 2, and `test_a.csv` and `test_b.csv` are the text they should give. For the other files, the tests only know a checksum of the text. The last byte of a version 2 file is a checksum too, and `logs.py` has to refuse a damaged file with a `ValueError`.
