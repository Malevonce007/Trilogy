# Changelog

## 1.1.1
- New logo: white wings on black, for the window, the taskbar icon and the .exe

## 1.1.0
- Temperature tab: every drive's temperature read live every 10 seconds, with the drive's own warning and critical limits, extra NVMe sensors, highest and lowest temperature ever and time spent too hot
- Memory module temperatures when LibreHardwareMonitor is running; otherwise the app says they can't be read
- Memory tab shows the hottest module's temperature
- A drive that has spent time above its maximum operating temperature gets a Caution finding
- The report includes temperatures

## 1.0.0
- First version
- Drives: NVMe health log, ATA SMART with thresholds and Device Statistics, Windows reliability counters
- Verdict per drive (Good, Caution, Bad, Unknown) with the reason for each finding and the source of every figure
- SSD lifespan as a range in years, from the drive's own Percentage Used and total written, at your measured pace and at light, normal and heavy use; optional TBW from the spec sheet
- Memory: modules, Windows Memory Diagnostic result, WHEA memory errors, memory-related blue screens; health only, no years
- Test memory... runs Windows Memory Diagnostic after asking
- Save report... writes a text report of everything shown
- Demo mode (TRILOGYCH_DEMO=1)
