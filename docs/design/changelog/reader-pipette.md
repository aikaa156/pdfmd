# Reader: take a colour with the pipette

Commit: 33cfe2c8.

The pipette reads the topmost mark before opacity and the PDF before
darkening. Arrow keys move by a pixel, Shift by ten, Enter picks and
Escape cancels. Whole screen appears when EyeDropper is present.

Edge first lacked the pipette. Tests cover the stored colour on a
translucent line, neighbouring pixels, the position of the hint,
a white page in dark mode, Undo, cancellation and simulated screen
sampling. WebView2 exposed the API in an offscreen secure window. An
actual screen pick and macOS remain untested.
