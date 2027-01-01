# PDF table: Watermark and Letterhead

Commit: 7ae05e20.

Watermark adds text or a picture over the pages. Letterhead puts the
first page of a PDF behind them. Opacity and resolution are adjustable.
The new artwork becomes an image, shared across pages of the output.
An opaque page can cover the letterhead.

Tests: both the table and the service lacked layers. A first writer
lost the original stream when it had an empty dictionary. The test
now reads both layers and the text between them. Edge downloaded a
four-page output and pypdf checked the order and text on all four.

One output can have one image per layer. A merged tray with competing
images must have a single choice applied before Save. Large images and
many trays count towards the request size limit.
