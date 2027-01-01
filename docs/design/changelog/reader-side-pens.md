# Reader: pens at the side

Commit: 8a18fb44.

The reader can put the four drawing tools on the left and keep a single
row above the page. The option starts off. The supplied drawings use
the current colours. Undo, Redo and tool options use the same buttons
and commands as before. While drawing, the pens slide out of the way.
Reduced motion disables the animation.

Tests: the setting was missing. Edge now checks the positions, Escape,
keyboard use, saved preference, retraction during a stroke and returning
to the toolbar at 720 pixels.
