# Experimental native BloodObserve desktop interface

Paste a telemetry JSON object and click Analyze events; the desktop uses an exact snapshot of the verified BloodObserve kernel; CI checks that it matches the CLI implementation except for namespace and benchmark. Clear resets the form. This is an early interactive interface rather than a complete observability platform.

Requires Blood 0.0.26 and the native UI prerequisites documented at https://github.com/anomalyco/blood/tree/v0.0.26/pkg/ui. Linux headless compilation does not imply rendering support.

```sh
cd desktop
blood pkg lock
blood check
blood test
blood build observe_desktop.main -o observe-desktop
./observe-desktop
```
