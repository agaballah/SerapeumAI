# Third-Party Notices

This file summarizes third-party runtime and development components relevant to SerapeumAI publication hygiene.

It is not a full legal dependency audit. Before a broad public release or commercial redistribution, run a complete dependency-license review against the exact locked environment and packaged artifact.

## Current source-only distribution disposition (EV533; previous EV329 baseline retained)

The next authorized consolidated owner-only candidate must use the already-qualified PDFium 5.15.2 profile (not historical PyMuPDF), controlled IfcOpenShell source build, pinned OCR 5.5.6 English and Arabic, exact Qwen3.5-9B/llama.cpp profile, and the existing native DWG, RVT/RFA and MPP helper source/notice staging. Current source policy 61 builder pins (60 prior + fpdf2) and eight incumbent IFC wheel receipts, 71+6 corresponding-source archive pins (70 prior + fpdf2 + six pinned IFC inputs) and 54+2 OCR worker pins were reconciled without a new installer. Earlier 46 Python scopes and 73 OCR notice paths describe exact **historical** artifacts; regenerate actual installed inventories for the final source identity. Existing native helper source/notice packs remain necessary alongside the final kit; no test corpus, source-development LibreOffice/JDK21 environment, RapidOCR/font evaluator assets, embedded-PRC helper or separate model dependencies authorized. Do not mistake an optional/unavailable capability for an installed function. Current frozen legacy Office conversion is explicitly held: native DOC main-story text, fields and header/footer evidence now captured without a converter; complete printed/table layout, hidden or tracked text status and legacy PPT content are not certified. Apache POI HWPF and olefile are development-only independent verification tools, not packaged dependencies.

Distribution staging now keeps the exact protected document-reader manifest aligned with the deliberately omitted 44 prior system UCRT/API-set DLL copies; retained hashes are unchanged and no new file becomes trusted. The adapted OpenQTO 0.0.1 original license and NOTICE are copied under `third_party/OpenQTO-0.0.1/`; original attribution below is retained. The currently authorized Microsoft Visual Studio Community exception is an internal development tool; user eligibility/terms and exact redistribution rights remain separate from software functionality. There is no public release approval. Final current source pin, exact installed notices and corresponding sources, physical disconnected Windows and engineering tasks still require the one consolidated acceptance build. No build was run in EV329.

## Runtime and platform posture

SerapeumAI is a Windows-first, local-first desktop application. The full managed development candidate bundles the exact pinned internal CPU runtime/model and both OCR languages. No separately installed language model provider or cloud account is required in that candidate; physical clean-machine and delivery acceptance are still pending.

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

### Selected coordinator profile (source preparation only; no new package)

- Qwen3.5-9B Q4_K_M, quantization by LM Studio team with llama.cpp b8185 (runtime used for evaluation is b13494). [Exact GGUF upload](https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF/tree/d9006465af6fc714af653e381fbfa55ead5af84b), SHA-256 `cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13`, 5.63 GB. The original model and quantization card identify Apache-2.0. Preserve source license and the quantizer changes/attribution in any authorized redistribution; no independent authority, physical laptop qualification or release is implied.
- [Original model license at checked revision c202236](https://huggingface.co/Qwen/Qwen3.5-9B/blob/c202236235762e1c871ad0ccb60c8ee5ba337b9a/LICENSE), unchanged [local copy](packaging/third_party/qwen35-9b-candidate/qwen-LICENSE), SHA-256 `bbedc3fda3305820b977265f01b8619d87570a6739de3a5582c3464840f1e57a`.
- [Quantizer source card at checked revision 1379f25](https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF/blob/1379f25c6b505a3fc737bd7818cb09389cf807c1/README.md), unchanged [local attribution copy](packaging/third_party/qwen35-9b-candidate/quantization-README.md), SHA-256 `96c83488a77028fe35234a401cb6166102701e3ae4593d692e7ec5f53eb5a6a9`. The stager requires both notices for the selected profile. It never downloads, substitutes or accepts two model weights. Old trial profile remains separate.
- nanoPRC b27448c402b8705c5ecc9bad550fd4cb635318c8 and zlib f9dd6009be3ed32415edf1e89d1bc38380ecb95d used by the internal embedded-PRC qualification helper only; no AGPL binary distribution authorization. Do not silently bundle this optional helper with the final app.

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


## EV139/EV140 delivery-evidence reconciliation (no release)

The exact successful hosted managed installer [51055882748](https://github.com/agaballah/SerapeumAI/actions/runs/51055882748) is retained as the functional baseline (3bb62428; verified app receipt 17546700385 and full setup proof 17546252184). It still bundles PyMuPDF 2.3, the incumbent IfcOpenShell 0.8.5 wheel and OCR 5.5.0. Its functional success is not distribution approval. The bound Qwen2.5-1.5B-Instruct Q4_K_M internal sample and app-owned llama.cpp b13494 CPU runtime are exact pinned test assets with upstream notices, not Serapeum-trained weights or new model licensing. Do not distribute the full installer solely because it worked.

The next isolated combined candidate reuses the **already tested** PDFium 5.15.2 replacement and OCR 5.5.6 candidate (54 native files matched and 73 verified notice paths), together with the exact same proven app-owned local runtime. [PDFium binding and dependency license notice requirements](https://github.com/pypdfium2-team/pypdfium2/blob/main/README.md#licensing) and [PyMuPDF publisher licensing options](https://pymupdf.io/licensing) are distinct; the alternative build aims to exclude MuPDF from the packaged bytes rather than buy a license or change Serapeum's Apache-2.0 license. Preserve incumbent default and full baseline; this is an alternative trial candidate, not a default reader switch or release.

Material residuals: IfcOpenShell corresponding-source/compiled dependency obligations and Microsoft runtime/other native dependency redistribution review remain open even if the PDFium package succeeds. OCR 5.5.6 notice and provenance receipt is stronger than 5.5.0, not blanket legal clearance; source and component-specific obligations still need disposition prior to distribution. No need to repeat component discovery already in the governed source inventories. The real engineer trial remains awaiting exact authorized kit and permission.

**EV141 exact combined candidate PASS.** [Hosted run 51061189557](https://github.com/agaballah/SerapeumAI/actions/runs/51061189557), artifact 17549142710 SHA256 904874118f9ece9f74638cdb8761760dcb02c538759fc2a35b502c88efa50680 verified; setup SHA256 918c3bd7559e5bbcfc5fe431b2d61f37fc6980c1f182b7db3ed55d322752360f. Exact PDFium binary and 37 wheel notice paths matched portable and installed; MuPDF member list empty in both. OCR 54 native files, 73 notices, 132 total OCR files matched staging, 26 managed runtime/notice/model files; 6550 total installed file hashes verified. The actual local engineering journey passed. This resolves the observed MuPDF packaging barrier for this alternative only. It does not establish remaining compiled IFC/CRT/native source obligations or authorize distribution. Keep the verified baseline intact and use a separately authorized owner-only trial path; no public binary was uploaded.


## Owner-directed distribution gate (EV142)

The owner chose to finish distribution requirements before engineer trial. The working installed PDFium/OCR/CPU alternative is unchanged. Distribution audit is separate from product tests. Verify obligations rather than assume all software labeled open source is eligible for this exact packaged combination.

1. **Frozen Python and isolated IFC companion:** actual observed PyInstaller TOC, package RECORD/METADATA, Python base-runtime notice, bootloader notice and exact pip source reports. Stage every declared and discovered package notice with SHA-256; classify missing/unmapped inputs. Use candidate version constraints from the verified EV139 build and pinned PDFium wheel; derive real artifact hash lock from actual download reports.
2. **IFC:** incumbent wheel and wrapper have exact upstream archive identity and core LGPL notices; original producer link/build-source evidence is incomplete (EV87). Determine actual corresponding source and compiled third-party contributions or build controlled, functionally equivalent upstream source candidate. Preserve file reading functionality, supported schemas, app-local isolation and replaceable dynamic sidecar.
3. **OCR/CPU/PDFium:** EV141 exact runtime/notice receipts retained. Complete component-specific source and notice obligations; hash matching is not blanket permission. PyMuPDF removed from isolated delivery-oriented build without changing incumbent default.
4. **Microsoft native runtime:** installed package has VCRUNTIME140/VCRUNTIME140_1, UCRT/API-set DLLs, and wheel-bundled renamed MSVCP140 DLLs in NumPy/pandas/Shapely. [Microsoft redistribution guidance](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) and [REDIST guidance](https://learn.microsoft.com/en-us/cpp/windows/determining-which-dlls-to-redistribute) make eligibility and exact allowed DLL identity separate from downloading a free runtime. [Visual Studio Community](https://visualstudio.microsoft.com/vs/community/) provides an individual-developer route at no charge subject to its terms; do not assume owner has accepted or every current binary is covered. Match actual bytes/origin and applicable terms first. Do not sign terms or purchase anything on owner's behalf.
5. **Final delivery:** exact source/build materials and notice package alongside artifact, checksums/version and applicable license dispositions; clean disconnected Windows validation and actual owner-approved five-task review before broad publication. No public release or main merge without separate owner authorization.

This is a work register, not legal advice or clearance.

### EV143 observed Python input and notice evidence

[EV142 successful audit-only run](https://github.com/agaballah/SerapeumAI/actions/runs/51065118503), verified artifact 17549793021 SHA256 f05be580a6efa304e6dca17821f4ce765dbcbb9820b5253e3d816e3ef36b3c03. 46 actual distribution-scope rows, 45 with wheel notices, zero unmapped TOC inputs; IfcOpenShell 0.8.5 has no wheel notice, but exact existing independently packaged core COPYING and COPYING.LESSER match the audit archive. Do not conflate core notices with corresponding source. The new [receipt](docs/internal/SERAPEUMAI_DISTRIBUTION_PYTHON_EVIDENCE.json) records exact wheel/mapped package/notice paths and digests. 59 recorded builder wheel hashes and 8 private IFC wheel hashes. Packaging 26.4 was preinstalled: pin its published PyPI wheel explicitly for the next controlled build (not retroactive provenance for the old build). The [builder lock](packaging/distribution-build-win-py312.lock) and [IFC lock](packaging/distribution-ifc-win-py312.lock) use exact hashes, binary only; audit lane verifies both pip installation reports and notice receipt. This is not a general SBOM for native source or a released installer. Native DLL source obligations and Microsoft eligibility remain open.

### EV144 verified locked audit and compiled source work

[Run 51067524261](https://github.com/agaballah/SerapeumAI/actions/runs/51067524261) PASS; artifact 17551063477 digest ace720024ca7ffd2964a489a14318c5f0a892fdca3d517b70a2823995309698a independently verified. Actual hash-lock recheck 60 builder/8 IFC installs, 46 observed distribution-scope rows, zero unresolved notices or unmapped inputs. Separate upstream core notices valid for incumbent IfcOpenShell, corresponding-source gap remains.

[OCR source receipt](docs/internal/SERAPEUMAI_OCR_556_CORRESPONDING_SOURCE_RECEIPT.json): all 15 GPL/MPL-containing MSYS2 component recipes match the exact source tarballs retrieved from official index and prior observed binary recipes; three additional pinned CRT, TIFF and Tesseract upstream source archives, total 18 and 156,543,740 bytes. These are retained for an eventual accompanying source package; no binary or source archive publication yet. This addresses the source-availability risk, not prior approval of any licenses. Keep source delivery/relinking/replaceability and applicable license terms at delivery gate; existing 54 exact DLL/exe/73 notices proof remains.

[Controlled source recipe](packaging/ifc-controlled-source-inputs.json) for the already-evaluated e1c61d7 raw IFC candidate, compiling all schemas from pinned source with optional geometry kernels disabled, Boost/Eigen/zstd pinned and the two package submodule sources pinned. zstd is needed by native upstream IFCView serializer regardless of RocksDB setting. No substitution unless source build, link-source receipts, independent raw geometry/quantity-metadata extraction parity and installed product integration qualify. Old entire incumbent retained. No binary artifacts are published by source comparison lane.

### EV145 exact native source receipts and incomplete source bundle

- [Native provenance receipt](docs/internal/SERAPEUMAI_NATIVE_SOURCE_PROVENANCE_RECEIPT.json) ties 30 exact CPython embed native members to 57 installed-candidate paths, exact locked Shapely GEOS DLLs and native GEOS 3.14.1 version string to tagged Windows recipe and official source archive, pypdfium2 recorded native version with the exact wheel notice receipt, plus four official PyPI source archives.
- [Cargo source receipt](docs/internal/SERAPEUMAI_EZDGN_CRATE_SOURCE_RECEIPT.json): all 47 registry crates in the published ezdgn Cargo.lock verified by SHA-256, 96 original license/notice files staged and verified from all locked crates, including non-linked or platform-specific inputs for conservative notice coverage. Reproducible script `scripts/stage_ezdgn_crate_notices.py` (build-time only); actual final installer staging remains required.
- [Candidate source manifest](docs/internal/SERAPEUMAI_CANDIDATE_SOURCE_BUNDLE_MANIFEST.json) and `scripts/build_distribution_source_bundle.py`: exact 70 archive source set, 173338807 input bytes, 173368681-byte internal ZIP hash b3a57d26f2a7422c86eee3f3921a708ed57cfd27ce8ee15998e281b53014bc21, all member hashes read back. **Incomplete and not published**; final source must accompany the correct distribution and expand to actual qualified IFC build, with source rights/replaceability where applicable. No release permission implied.
- [Microsoft runtime receipt](docs/internal/SERAPEUMAI_MS_RUNTIME_PROVENANCE_RECEIPT.json): actual official CPython 3.12.10 runtime members and renamed exact MSVCP140 copies from original NumPy/pandas/Shapely artifacts (versions 14.40.33810.0, 14.44.35229.0, and VCRUNTIME 14.42.34438.0), 44 SDK/API-set copies; Windows-only signature and SDK redist provenance probe captures evidence, not owner eligibility. [Microsoft redistribution](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) requires applicable licensed developer rights; copyright and signed object lineage are separate questions. No terms acceptance on owner's behalf.

The source-built IFC candidate launched in EV144 has passed six source archive checks and pinned dependency build; all-schema compilation remains in progress. Incumbent reader and all passing app evidence unchanged.

### EV146 Microsoft signed runtime objects and scoped modern Windows candidate

[Run 51070756769](https://github.com/agaballah/SerapeumAI/actions/runs/51070756769), artifact 17552246260 independently verified at SHA256 f4419aa9ddd47b4cda4c467bccf947ac5bce0376081d0d8f5a5226be0e4437cb. All five archived MSVCP/VCRUNTIME member signatures Valid with Microsoft signer, exact previous wheel/CPython file bytes; no matching source location found for any of 44 prior app-local API-set/UCRT copies across five installed SDK redist directories and System32. Do not treat unidentified system copies as redistributable. [Microsoft Universal CRT deployment](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment) describes Windows 10/11 system UCRT behavior. Prepare isolated modern Windows 10/11 delivery profile omitting just those exact previous OS copies using `scripts/stage_modern_windows_runtime.py`; fail closed if path/hash/size changed, preserve all Microsoft VC runtime DLLs and existing successful baseline. Hosted and physical offline candidate tests required; no action on real user computer or unsupported older-Windows claim. Microsoft developer license/redistribution authorization remains separate and unresolved.

### EV147 source cache reconstruction and candidate source-built IFC staging

The cloud disposable source cache was reset. Repository manifest retained every source URL, hash and byte count. New opt-in build-time `--download-missing` restores missing archives, validates exact size/SHA and never accepts partial/tampered files; ZIP generation uses fixed timestamp/mode. [Rebuild receipt](docs/internal/SERAPEUMAI_SOURCE_BUNDLE_REBUILD_RECEIPT.json): 70 exact source archives retrieved, 173338807 source bytes, 173370081 ZIP bytes, SHA256 2b8194fb8720949f809459f802304a9fdd2bbe0508da7e786c1a7e4d0fa6f999; second ZIP byte-identical. Historical EV145 ZIP hash differs only in archive metadata/format, not member source content. Still incomplete/internal, no archive upload or release.

Opt-in `scripts/stage_controlled_ifc_package.py` requires actual source-build parity and exact native inventory/source inputs, copies only the qualified source package into the fresh private sidecar with a strict non-incumbent dependency wheel lock and separate source notices. All six pinned source notice families required. `scripts/prepare_controlled_ifc_app.py` patches only the exact reader-version guard in the disposable candidate checkout, after qualified proof; not a default change. Source-built native stage/installed proof awaits actual full-schema comparison; old reader and full hosted engineering proof unchanged. Seven local fail-closed/reconstruction tests PASS. Microsoft owner eligibility and clean offline/final engineer approval remain open.

### EV149: owner decision and exact native runtime packaging correction

Ahmed confirmed individual personal development and approved Visual Studio Community as the free internal developer route; end users do not need Visual Studio. This is product approval, not proof of actual Microsoft license acceptance. Use the [2022 redistribution terms](https://learn.microsoft.com/visualstudio/releases/2022/redistribution); no purchase or acceptance on behalf. Source build succeeded in run 51068865457, comparison stopped before IFC reading because runtime companion DLLs were located outside the Python package. The final internal candidate stages the exact 31 IFC and three Boost built DLLs with hash/size verification and duplicate-Boost check before mandatory same-job parity, then package validation. No final binary distribution or clearance yet.

### EV150: source-built IFC parity and notice-install proof

EV149 run 51083100750 passed exact source DLL stage, eight schema/publisher probes, 2540 raw records and 94 independent IDs, locked 60/8 input audits and 46 scope rows, complete candidate source manifest/index, 44 system DLL exclusion, and actual installer payload/notice proof. The GUI stopped before project intake due to external OpenWith foreground blocking, not a demonstrated product recovery defect. No installed IFC GUI/recovery/uninstall proof yet. Preserve exact safe evidence from the possible prior accidental test-model inclusion; original artifact removal requires repository-owner action; new evidence filtering excludes runtime/model/archive binaries. No actual release authorization or claim of complete legal clearance.

### EV153 hosted distribution candidate technical acceptance

[Run 51113022984](https://github.com/agaballah/SerapeumAI/actions/runs/51113022984) and [verified final receipt](docs/internal/SERAPEUMAI_EV152_FINAL_DISTRIBUTION_RECEIPT.json) establish exact hosted installed package, 76-archive corresponding-source candidate, 46 locked Python scopes with no missing/unmapped notices, verified IFC native source build, modern OS-copy exclusion, OCR and real local model, independent restore, occupied-target refusal and scoped uninstall. No actual installer or model binary in uploaded evidence. All final workflow steps passed. Owner-approved individual Visual Studio Community route is recorded, actual acceptance of applicable terms is not asserted; no public delivery approved. Actual distribution requires corresponding-source and notices delivered with the exact qualified package and applicable license obligations, and clean offline physical acceptance.

### OpenQTO source reuse (source-only next candidate)

Pinned historical Apache-2.0 OpenQTO 0.0.1 revision
`9459357913b1a7d5057747fcb3389050fff61e5e`, Copyright 2026 Kareem Safwat.
Adapted straight closed LWPOLYLINE geometry kernel only; exact upstream
license and NOTICE retained in `src/engine/quantity`, attribution in root
NOTICE. No newer noncommercial upstream source admitted, no agent/plugin
or complete calculation engine imported. Uses already locked ezdxf and
Shapely, not a new proprietary SDK. No unverified repair, curves, scale
guess or 3D extrusion. U04 modelspace source/handle/layer/explicit units
gate remains, independent Decimal geometry checks and pre-approval
recomputation required. Future consolidated distribution audit must
confirm actual installed notice and dependency/source scope; no new EXE.


### Cadkit 0.5.8 (adapted source layout only; MIT)

Source: [pycadkit 0.5.8](https://pypi.org/project/pycadkit/0.5.8/), `crates/cadkit-dgn/src/native/decode_v8.rs`, note_dimension. Bounded type-33 note points and type-26/type-28 B-spline scalar arrays, type-37/type-39 tag values/definitions and dependency-linkage layouts, type-7/type-17 native source text layout fields (including raw text baseline and node formatting), and type-95 source level table identity/240-byte raw symbology and string-linkage fields are adapted from the same pinned source (decode_v8.rs and linkage.rs), with corroborating level-table fields from the already-noticed ezdgn 0.3.2. Unknown 104-byte symbology remains held. No cadkit binary/library dependency is distributed.

MIT License

Copyright (c) 2026 TNYCL (https://tnycl.com)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.


### EV522: Existing PDF report path, source-level fpdf2 candidate
Official fpdf2 2.9.0 [release](https://pypi.org/project/fpdf2/2.9.0/) is pure Python and LGPL-3.0-only per exact wheel metadata. Python >=3.11; existing target 3.12.10. Exact published wheel e57f9eb183a61bbfc1a16ccb3eb68654f9ef3de0d9a78e37015a0df2eb29ab89 and corresponding released source af2e7e06a5a2f9e32e24b146b56f58166142dfff45f55370ab03bfac9c8e3e21 retained, matching exact license and original ICC notice. Actual cloud runtime fpdf2 2.9.0, Pillow13.0.0 and fonttools4.61.1; exact installed notices retained in recovery/EV522_PDF_REPORT/dependency/receipt.json and accompanying files. H03/H05 remain held: actual packaged Windows dependency versions/notices and LGPL combined-work conditions (including replaceability/relinkability, corresponding source availability and applicable notices) must be independently satisfied before redistribution. No new EXE, current source test does not qualify installer compliance.


### EV533: PDF report targeted source-side distribution delta (not installed acceptance)
The official exact fpdf2 2.9.0 wheel and full source archive previously retained in EV522 match published SHA/bytes. The controlled 3.12 builder lock adds only fpdf2; Pillow13.0.0 and fonttools4.69.1 remain the existing exact Windows pins. Wheel metadata declares LGPL-3.0-only; separately licensed sRGB2014 ICC profile notice is now explicitly staged and verified, along with the exact core LICENSE. The source archive manifest and existing six-input IFC composition now include fpdf2. The PyInstaller hook selects external Python source ("py"), the preflight verifies inputs and exact notice bytes, and the post-Analysis guard requires external source and rejects fpdf in PYZ. The exact lock/notice validator refuses missing or modified fpdf notice records. See [replacement and release obligations](packaging/FPDF2_REPLACEMENT.md) and [LGPL v3](https://www.gnu.org/licenses/lgpl-3.0.html). Actual external-source installed compatibility, replacement and local report test, complete combined-work notices and applicable corresponding-source delivery remain mandatory before redistribution, not inferred from this source recipe. Optional RapidOCR/ONNX source reviewer is excluded; optional dedicated IFC distribution register remains fail-closed frozen, separately from the controlled incumbent IFC sidecar. No extra model assets admitted. Exact prior source receipts remain valid only for their prior scope. No EXE, CI or new Windows license clearance.

## EV566 selected-model Vulkan source candidate (not installed release)

Exact upstream b13494 Vulkan archive SHA-256 `8f818781ad7e71cd4456761a57a8dde9b070dc4ec925d8aa76fc5ba84985452f`. The existing CPU binary member hashes and Qwen model/license remain unchanged; only `ggml-vulkan.dll` is additionally staged. No Vulkan SDK/graphics driver, proprietary CUDA library, RPC or fit helper tool distributed. Seven exact upstream license texts are in `packaging/third_party/managed-vulkan-candidate`; five corresponding pinned source archives are recorded in the candidate source bundle manifest (shaderc, glslang, SPIRV-Tools, SPIRV-Headers, Vulkan-Headers SDK 1.4.357.0). Their open-source attribution and full licenses accompany the candidate. System GPU driver and telemetry prerequisites are separate. Installed binary/notice inventory, clean offline hardware, engineer trial and owner approval remain mandatory.
