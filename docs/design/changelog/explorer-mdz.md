# Windows: Convert with Colophon for MDZip files in Explorer

Commit: `19fb409e`.

The optional Explorer command and the Windows program still listed the types
supported before Convert could read MDZip. Selecting an .mdz file now sends it
to Convert, also in a selection with other documents. Opening it normally is
unchanged.

Tests: on Windows the installer list check and the mixed selection check both
failed before the change. All 44 Windows self checks and 11 focused installer
and conversion tests passed afterwards. The Explorer menu on an installed
copy has not been tried.
