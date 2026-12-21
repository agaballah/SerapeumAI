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

The isolated reader includes the [IfcOpenShell 0.8.5 Windows Python 3.12 wheel](https://pypi.org/project/ifcopenshell/0.8.5/#files). The wrapper in the [Windows package inventory for run 50620114699](https://github.com/agaballah/SerapeumAI/actions/runs/50620114699) was byte-identical to the published wheel wrapper: SHA-256 `354f439b6f9e94d588a2e9b675fd65e6597cf312d0bc429ed6c7c2da2b2f24b0`. The wheel SHA-256 was `7927921dbfd18024f44780880c37e48460bbca7476da3b0c2607e044b31521d5`. Metadata matched and declares LGPLv3-or-later; the wheel contains no standalone IfcOpenShell license text. The matching [upstream release tag](https://github.com/IfcOpenShell/IfcOpenShell/tree/16723d11cab9bc8a13b4e025a00d39445ccc462e) supplies [COPYING](packaging/third_party/IfcOpenShell-0.8.5/COPYING) and [COPYING.LESSER](packaging/third_party/IfcOpenShell-0.8.5/COPYING.LESSER). Packaging now copies both unchanged to `third_party/IfcOpenShell-0.8.5/`; Windows CI checks their hashes in the detached ZIP. This closes a missing-notice action only when that build passes. Exact corresponding source and compiled dependency obligations, including the native companion, still require review.

**EV87 Windows provenance read-back.** [Upstream publishing job](https://github.com/IfcOpenShell/IfcOpenShell/actions/runs/24346587047/job/71089071932) succeeded at the v0.8.5 Python release tag, but its [Makefile](https://github.com/IfcOpenShell/IfcOpenShell/blob/16723d11cab9bc8a13b4e025a00d39445ccc462e/src/ifcopenshell-python/Makefile) selects an earlier Windows [binary build source revision](https://github.com/IfcOpenShell/IfcOpenShell/tree/1c5b825d8ef05ab9d14a15dac12e9eae2f5a37c2) and downloads [this build ZIP](https://s3.amazonaws.com/ifcopenshell-builds/ifcopenshell-python-312-v0.8.5-1c5b825-win64.zip). Native wrapper SHA-256 354f439b6f9e94d588a2e9b675fd65e6597cf312d0bc429ed6c7c2da2b2f24b0 matches all three: upstream ZIP, exact [PyPI Windows wheel](https://pypi.org/project/ifcopenshell/0.8.5/#files), and exact SerapeumAI archive artifact 17375082711 (also cross-checked against inventory 17375238378). The Python wrapper also matches across all three; the inner SerapeumAI archive digest was verified before reading its files. The original job log is no longer available (HTTP 410); the build recipe is not a complete record of compiled dependencies. Next: pin and capture the dependency source revisions, patches and linker/build outputs in a controlled native build, or qualify a candidate with that provenance already available. Regulatory or redistribution clearance is not asserted. Upstream ZIP SHA-256: `646dd5271f88266a80a409866e137fa96bcd84b9080d66274c04323fe718d3aa`. The [Windows dependency recipe](https://github.com/IfcOpenShell/IfcOpenShell/blob/1c5b825d8ef05ab9d14a15dac12e9eae2f5a37c2/win/build-deps.cmd) specifies several versions (e.g. Boost 1.86.0, OCCT 7.8.1 and CGAL 5.5.5) but does not specify an immutable MPIR checkout in its invocation. Those source declarations do not prove which code was linked into the published binary.

**EV88 candidate comparison, not a distribution route yet.** On Linux Python 3.12, ran the unchanged production IFC sidecar from cfe2980 separately with stock 0.8.5 and [0.9.0.post1](https://pypi.org/project/ifcopenshell/0.9.0.post1/) after moving its three native plug-ins (CGAL, CGALSimple and SVGFill) out of the isolated test runtime. [buildingSMART Duplex IFC2X3](https://github.com/buildingsmart-community/Community-Sample-Test-Files/tree/7ddf57a201f88a0c213d5322b02ed15e94a60a40/IFC%202.3.0.1%20%28IFC%202x3%29/Duplex%20Apartment) verified against original LFS SHA-256 b347a2c8aa8fff6db896a4417a9c50c22ac0ccd7c5cfc22b99b8d29336c606ed: 2,540 records matched including value and provenance fields (order-independent); independent STEP oracle matched 94 exact door/window/wall GUID-to-storey mappings across four storeys. Two synthetic IFC4 revisions extracted 30 matching records each, with same wall GUID, millimetre units, wall without property set, and PSet FireRating change 2HR to 3HR. All outputs stayed RAW_SOURCE_NOT_VALIDATED. This is source-level sidecar parity, not Windows, installed application, database recovery, source-built binary, geometry or redistribution qualification. Next: isolated Windows equivalent and PE/archive inventory before attempting or adopting a controlled source build. Upstream v0.9 offers WITH_CGAL=OFF in CMake; no new product defaults or binaries were adopted. See [upstream v0.9 CMake controls](https://github.com/IfcOpenShell/IfcOpenShell/blob/v0.9.0/cmake/CMakeLists.txt). Stored-record equality disregards the expected reader-version metadata difference; it does not claim geometry or engineering quantities.

## Exact packaged-reader checkpoint

[Run 50620114699, dependency-evidence artifact](https://github.com/agaballah/SerapeumAI/actions/runs/50620114699#artifacts) describes 6,460 ZIP members, 258 native files, 57 notice files, 10 copied distribution metadata records (NumPy appears in two packages), and 75 build-environment distributions. A build-environment record is not proof a dependency ships; use the exact native members, packaged metadata and PyInstaller analysis together.

- PyMuPDF 2.3 is inside `_internal/pymupdf/`, including `mupdfcpp64.dll`, with the `third_party/PyMuPDF-2.3/COPYING` notice. The project license is Apache-2.0; do not assume that copying the notice resolves the AGPL/commercial choice for distribution. For the free route, first evaluate a replacement against exact native text, page rendering, scanned and mixed Arabic/English OCR, drawn/image content, and same-source/version checks. Do not remove the working reader until parity is proven and the exact replacement build's third-party terms are audited.
- ezdgn 0.3.2 is actually present in `_internal/ezdgn/_core.pyd` (SHA-256 `22e6ae19d62af33c4c20c35dba9eb275a8b6b5233c98e9b09ff3b9e187794ca1`). The [pinned upstream MIT notice](https://github.com/neka-nat/ezdgn/blob/088e6449503f4be3b724b122fac4d9826bea80bf/LICENSE) in the wheel and the explicit packaged copy match (SHA-256 `edda919d4c21af4d045a51acf987801b7107d7ceb57ff81c0b064c564e266ae2`). This is packaging evidence, not general clearance for other dependencies.

### PDF replacement feasibility (not distributed)

[PDFium bindings and upstream licensing notices](https://github.com/pypdfium2-team/pypdfium2/blob/main/README.md) provide a possible alternative without changing the project's Apache-2.0 scope. The inspected published [5.15.2 Windows wheel](https://pypi.org/project/pypdfium2/5.15.2/#files) is `pypdfium2-5.15.2-py3-none-win_amd64.whl`, SHA-256 `74d1bace34fb01c660d0b64344d5a4b7d276942b7c6623c88ab59ea21c5acfbd`; it contains a PDFium binary plus 37 license-containing entries. Preserve the wheel-specific dependent notices and review them before any package adoption. [Source probe](scripts/pdf_reader_candidate_probe.py) was run in Linux with temporary synthetic sources. Both readers extracted the same native marker and rendered into the same observable bilingual OCR output, but neither reliably recovered the Arabic-Indic number in this fixture. Both engines also produced identical normalized native text for exact page 2 of the [FHWA FP-24 Errata](https://highways.dot.gov/federal-lands/specs/Errata-FP-24.pdf#page=2), including the method locator; this does not adopt the reference for a project. No Windows parity, exact span layout, dependency clearance, or deployed replacement is asserted.
