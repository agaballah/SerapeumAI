# Third-Party Notices

This file summarizes third-party runtime and development components relevant to SerapeumAI publication hygiene.

It is not a full legal dependency audit. Before a broad public release or commercial redistribution, run a complete dependency-license review against the exact locked environment and packaged artifact.

## Runtime and platform posture

SerapeumAI is a Windows-first, local-first desktop application. The current release-candidate path expects local runtime components to be installed and operated by the user where applicable.

## Important component families

The application may interact with or depend on components in these families, depending on the local environment and packaging state:

- Python and Python packages used by the application.
- Tk / desktop UI runtime components.
- SQLite and local persistence components.
- PDF/document processing libraries.
- OCR/PDF rendering tools where installed, such as Tesseract and Poppler.
- Local LM Studio-compatible model runtime.
- Local embedding/runtime support libraries.

## Local model/runtime note

Local language models are not distributed by this notice unless explicitly bundled in a release artifact. Users are responsible for ensuring that any local model they install or load is used under its own license and terms.

## No compliance warranty

Third-party notices do not change SerapeumAI's product boundary. SerapeumAI provides review assistance and does not provide guaranteed legal, contractual, regulatory, or compliance approval.

**Historical receipt fce9a386 (superseded as package identity, retained as evidence):** build [50464668409](https://github.com/agaballah/SerapeumAI/actions/runs/50464668409) ZIP SHA-256 `65f303926b4ec86d53562bcc60d8ef2410fcd5188800e7f2639775bfcf4d88dd`. PyMuPDF 2.3 native files and IfcOpenShell 0.8.5 companion are physically present; the portable package has root project notices, but the inventory surfaced no PyMuPDF-specific license file. Don't confuse this receipt with permission to redistribute. The IFC companion has files outside the primary PyInstaller analysis and must be audited separately.

## PyMuPDF 2.3

The Windows build pins PyMuPDF 2.3. Its upstream [license text at the exact 2.3 source commit](https://github.com/pymupdf/PyMuPDF/blob/09f4ff9e0666e071c71676780d444d9d0e55cbed/COPYING) is retained unchanged at [packaging/third_party/PyMuPDF-2.3/COPYING](packaging/third_party/PyMuPDF-2.3/COPYING) in source and at `third_party/PyMuPDF-2.3/COPYING` in packaged builds. [Artifex's licensing page](https://pymupdf.io/licensing) describes the AGPL and commercial options. Including the text does not establish that the combined application or packaged PDF binaries meet all redistribution obligations. The exact Windows CI package [50512334739](https://github.com/agaballah/SerapeumAI/actions/runs/50512334739) passed the packaged-copy check for the pinned PDF notice. No commercial license or legal clearance has been assumed. Do not distribute on this basis.

## IfcOpenShell 0.8.5

The isolated reader includes the [IfcOpenShell 0.8.5 Windows wheel](https://pypi.org/project/ifcopenshell/0.8.5/). The downloaded candidate inventory detected its package metadata but no associated notice file. Exact Windows wheel source correspondence and obligations for its compiled dependencies still require verification; do not substitute a license from a different version or a finding about a Linux wheel.
