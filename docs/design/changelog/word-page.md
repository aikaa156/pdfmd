# Show the Page for Word files

Commits: `a57e7a23` (renderer).

Show the Page opens a paginated preview beside the Word actions.
Leaving the file stops it. Without LibreOffice the other actions remain.
A Word page has its own short-lived LibreOffice process and profile.
It cannot replace a build or evict a saved result. Linked pictures stay
out even when they have been enabled for ordinary conversions. A
protected archive cannot start the renderer.
