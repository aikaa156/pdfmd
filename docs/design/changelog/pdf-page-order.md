# PDF table: More and page order

Commits: pending.

More searches the available page tools. Copy inserts the selection after
the last selected page in each tray. Reverse swaps the chosen positions.
Fronts and Backs takes two trays. The first holds the fronts and may have
one extra page. The second holds the backs in reverse order. Choose The
backs are in order to switch. One Undo brings both trays back.

Tests: the model first lacked interleave and Edge found no More button.
The model checks odd and even stacks, copies and reversal. The browser
checks the two stack orders and using Enter to copy without reopening More.
