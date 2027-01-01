# PDF table: Same Size and Crop Margins

Commit: abfaf375.

Same Size fits chosen pages on A4 or Letter, centred with the aspect
ratio kept. Pages with annotations stay out until their positions can be
transformed too. Crop Margins detects white space from a page image and
sets the crop box. It hides content without removing it.

Tests: the model lacked geometry and the service refused it. Python checks
a rotated sheet, invalid bounds, clipping and links. Edge previews both
operations and Undo. Real scans and unusual page boxes still need trials.
