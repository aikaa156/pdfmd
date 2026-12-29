# Reader memory measurements

The baseline is cc28e79a. The change is 72a90ea0. Both use the Release net48
Windows executable and an isolated embedded Python 3.14.11 with pypdf 7.4.2.
Use a fresh reader process per document size and a dedicated settings directory.
Do not use personal documents.

Generate A4 PDFs with ReportLab, invariant output and compression disabled.
For every page draw 40 lines of Helvetica at x = 40 and y = 800 − 18j,
where j starts at zero. Use "Page N line M Reading text for a repeatable PDF tab test."
with page and line numbers starting at one. Make one file with two pages
(8,856 bytes) and one with 500 (2,027,066 bytes). This exercises long text
documents. Scanned pages and large embedded images are separate workloads.

Open copies with different names in the same group through command-line
forwarding. Allow 1.4 seconds after each launch and seven additional seconds
at 1, 5 and 20 tabs. At each stop take one Win32_Process snapshot and sum
PrivatePageCount in bytes for the host and all descendants by ParentProcessId.
Divide by 1,048,576 and round to MiB. This measures private commit. It does
not measure resident RAM or peak usage. Count Python children to check
forwarding. Stop opening files below 1,800,000 KiB of available physical memory.

| Pages per tab | Tabs | Before (MiB) | After (MiB) |
| ---: | ---: | ---: | ---: |
| 2 | 1 | 388 | 395 |
| 2 | 5 | 905 | 906 |
| 2 | 20 | 2,460 | 2,276 |
| 500 | 1 | 3,657 | 410 |
| 500 | 5 | stopped | 943 |
| 500 | 20 | stopped | 2,485 |

The original long document crossed the stop threshold at one tab. No larger
baseline is inferred. The 500-page result includes work still in progress at
the sampling time. The old layout could schedule work for the entire document.

A development run before the final render identity guard measured 397, 923
and 2,306 MiB for the short file and 410, 905 and 2,462 MiB for the long one.
Timing and WebView2 reclamation vary. Small differences need repeated runs
before they can support a performance claim.
