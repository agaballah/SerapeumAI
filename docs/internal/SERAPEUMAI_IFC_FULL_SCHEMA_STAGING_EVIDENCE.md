# EV103 — IFC upstream full-schema staging candidate

**Disposition:** a workable fallback candidate exists, but do not adopt it yet. Keep the incumbent 0.8.5. The published 0.9.0.post1 remains blocked as a replacement (EV102).

Upstream's [maintainer update](https://github.com/IfcOpenShell/IfcOpenShell/issues/10086) identifies a full-matrix staging build. Retrieved both Python 3.12 x64 archives from the [upstream build index](https://builds.ifcopenshell.org/) for [source commit e1c61d7328bcc5b98282c68d2b0492b5fa415ac1](https://github.com/IfcOpenShell/IfcOpenShell/commit/e1c61d7328bcc5b98282c68d2b0492b5fa415ac1). The PyPI release API, checked separately, still listed 0.9.0.post1 as its latest release at this checkpoint. The staging import reported version 0.0.0, so identify it by the indexed commit, platform and archive digest, not by the reported module version.

| Platform and exact archive | Observed SHA-256 | Result |
| --- | --- | --- |
| [Linux x64](https://s3.amazonaws.com/ifcopenshell-builds/ifcopenshell-python-312-v0.9.1-e1c61d7-linux64.zip) | cc4db0bb9504a9b45278efb4c1a47b9154b408f7e73da5a5ba0f2aa37dd4dadb | Isolated Python 3.12.16 runtime: 8/8 passed below. |
| [Windows x64](https://s3.amazonaws.com/ifcopenshell-builds/ifcopenshell-python-312-v0.9.1-e1c61d7-win64.zip) | a44d55818d1cb1234815a03454a7d94e71e6b49cae161f4b4f77391dea597e88 | Full ZIP integrity test passed. Contains CPython 3.12 AMD64 wrapper and all eight named parser DLLs. Not executed on Windows. |

## Repeatable check
On each platform, extract only its archive to an isolated import directory, keep the archive identity fixed, and check that `ifcopenshell.__file__` resolves there. For each case, use the same minimal STEP envelope as EV102, set FILE_SCHEMA to the exact identifier without rewriting it, and put `#1=IFCCARTESIANPOINT((1.,2.,3.));` in DATA. Open, check the returned schema identifier, entity type and three coordinates. Linux ran one process and matched all eight: IFC2X3, IFC4, IFC4X1, IFC4X2, IFC4X3_TC1, IFC4X3_ADD1, IFC4X3, IFC4X3_ADD2. The optional lark streaming feature was not exercised. The Windows ZIP was not installed and its membership does not establish DLL loading, packaging behavior or license clearance.

## Promotion gate
Require exact isolated Windows runtime result for the same matrix and representative unmodified IFC4X3-family files, application evidence through reopen and independent restore, and a native binary/source/license disposition for the selected redistributable build. This synthetic parser check is not geometry, quantity takeoff or engineering sign-off. No application/model/default or release change.
