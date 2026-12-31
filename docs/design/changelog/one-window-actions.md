# Colophon: Build belongs to the text in front

The main document used to be built even from a picture or PDF. In the web interface
a viewer now hides Build and the File menu leaves out builds, exports and project
archives. A Build command sent to a viewer cannot start or stop a job. A bibliography
or metadata file still builds the main document.

On Windows the viewer test failed first on a PDF and then passed. The web and
command tests passed with four skips. In Edge a picture
used to leave the result beside it. Viewers now fill the work area, and returning to
the text restores its layout. The browser check passed at widths of 1480 and 650
pixels.

Windows uses the page menu. Studio also tells the Mac menu bar which commands to
hide. A stale shortcut cannot invoke them. The state test first got no list and
now passes, including a return to text. AppKit still needs a check on a Mac.
