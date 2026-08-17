# Security policy

## Supported release

Only the newest release provided directly by Taymer is supported for customer
use. For the BSCI handoff, that release is Annotation Review 0.4.2 or newer.

## Application boundary

Annotation Review is an offline Windows desktop application. It reads Taymer
machine-export CSV and PNG files selected by the user, displays inspection
images, and writes customer decisions to a separate annotation folder. It does
not train models, execute content from the export, connect to network services,
or modify the source export.

The app accepts only PNG image paths that resolve inside the owning machine run
folder. This prevents an altered CSV from directing the viewer to an arbitrary
local file. Pillow decompression-bomb warnings are treated as errors.

## Distribution

- Send only the approved versioned EXE and its matching SHA-256 checksum.
- Do not send developer scripts, sample/customer inspection data, annotation
  folders, Python environments, or unrelated installers.
- The current build is not Authenticode-signed. BSCI IT should verify the
  checksum and scan the EXE with its endpoint protection before deployment.
- Taymer should code-sign future customer releases when an organizational
  code-signing certificate is available.

## Reporting

Report suspected security issues privately to the Taymer project owner. Include
the application version, SHA-256 checksum, Windows version, reproduction steps,
and any endpoint-security alert. Do not attach customer inspection images unless
the customer has approved their transfer.
