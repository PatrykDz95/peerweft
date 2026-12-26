# Linux GTK experiment

This isolated 64-bit Linux prototype calls GTK 3 and GLib directly from Blood. The two toggles exercise the production invitation and pause state machine with a monotonic clock. The invitation expires after two minutes. Pausing closes it and resuming leaves it closed.

It opens no profile, listener or real invitation. It renders two simulated devices using the same Blood SVG scene as the shipping app. The preview has no discovery, TLS, tray integration or actual file transfer.

Install the main Blood toolchain and GTK 3 development libraries and the SVG loader (librsvg2-common on Debian). From the repository root run

```sh
sh experiments/gtk/build.sh
./build/peerweft-gtk
```

The build copies the shared Blood modules into a temporary package to keep GTK dependencies out of the portable engine. For an automated check install Xvfb and xauth and run `timeout 20s xvfb-run -a ./build/peerweft-gtk --smoke`. The process opens the window, checks the rendered map width, toggles an invitation, pauses, resumes and verifies that the invitation stays closed.
