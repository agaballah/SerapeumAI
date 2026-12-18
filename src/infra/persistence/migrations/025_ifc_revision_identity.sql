-- IFC GlobalIds identify entities, not document versions. Preserve both
-- original and successor rows for identical IDs, without modifying old evidence.
BEGIN;
ALTER TABLE ifc_projects RENAME TO ifc_projects_old025;
CREATE TABLE ifc_projects (
    global_id TEXT NOT NULL, file_version_id TEXT NOT NULL, name TEXT,
    long_name TEXT, phase TEXT, raw_metadata_json TEXT,
    PRIMARY KEY(file_version_id,global_id),
    FOREIGN KEY(file_version_id) REFERENCES file_versions(file_version_id)
);
INSERT INTO ifc_projects(global_id,file_version_id,name,long_name,phase)
SELECT global_id,file_version_id,name,long_name,phase FROM ifc_projects_old025;
DROP TABLE ifc_projects_old025;
ALTER TABLE ifc_spatial_structure RENAME TO ifc_spatial_old025;
CREATE TABLE ifc_spatial_structure (
    element_id TEXT NOT NULL, file_version_id TEXT NOT NULL, ifc_project_id TEXT,
    parent_id TEXT, entity_type TEXT, name TEXT, elevation REAL, raw_properties_json TEXT,
    PRIMARY KEY(file_version_id,element_id),
    FOREIGN KEY(file_version_id) REFERENCES file_versions(file_version_id)
);
INSERT INTO ifc_spatial_structure SELECT * FROM ifc_spatial_old025;
DROP TABLE ifc_spatial_old025;
CREATE INDEX idx_ifc_spatial_parent ON ifc_spatial_structure(file_version_id,parent_id);
ALTER TABLE ifc_elements RENAME TO ifc_elements_old025;
CREATE TABLE ifc_elements (
    element_id TEXT NOT NULL, file_version_id TEXT NOT NULL,
    spatial_container_id TEXT, entity_type TEXT, name TEXT, tag TEXT, raw_properties_json TEXT,
    PRIMARY KEY(file_version_id,element_id),
    FOREIGN KEY(file_version_id) REFERENCES file_versions(file_version_id)
);
INSERT INTO ifc_elements SELECT * FROM ifc_elements_old025;
DROP TABLE ifc_elements_old025;
CREATE INDEX idx_ifc_elem_container ON ifc_elements(file_version_id,spatial_container_id);
COMMIT;
