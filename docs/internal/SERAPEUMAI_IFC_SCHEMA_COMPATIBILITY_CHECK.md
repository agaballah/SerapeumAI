# IFC reader compatibility hold

- Current reader: IfcOpenShell 0.8.5. Candidate: 0.9.0.post1.
- Environment: Linux, Python 3.12, official Linux wheels in distinct dependency roots. All fixtures use the same minimal STEP envelope and empty DATA section; only the FILE_SCHEMA identifier and file name differ. The reader was invoked via `ifcopenshell.open`; the returned schema_identifier was checked. This isolates schema recognition, not completeness or correctness of geometry, and is not a Windows live-app acceptance test.
- Upstream corroboration: [IfcOpenShell issue 10086](https://github.com/IfcOpenShell/IfcOpenShell/issues/10086).

| STEP schema identifier | 0.8.5 | 0.9.0.post1 |
| --- | --- | --- |
| IFC2X3 | Open | Open |
| IFC4 | Open | Open |
| IFC4X1 | Open | SchemaError: unsupported |
| IFC4X2 | Open | SchemaError: unsupported |
| IFC4X3_TC1 | Open | SchemaError: unsupported |
| IFC4X3_ADD1 | Open | SchemaError: unsupported |
| IFC4X3 | Open | SchemaError: unsupported |
| IFC4X3_ADD2 | Open | Open |

Retain the current default. Candidate evidence for a small IFC2X3 or IFC4 case is not sufficient to accept a replacement. Before proposing a replacement, compare the exact Windows companion against representative original exports labelled IFC4X3, IFC4X3_ADD1 and IFC4X3_ADD2 and show evidence holds correctly for a schema the reader cannot interpret. Do not relabel the original schema as a substitute for compatibility. Distribution and corresponding-source review remain separate.
