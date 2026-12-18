-- Preserve source ID and version as a compound identity. Legacy orphan records remain evidence, not invented parents.
BEGIN;
ALTER TABLE p6_wbs RENAME TO p6_wbs_old026;
ALTER TABLE p6_activities RENAME TO p6_activities_old026;
ALTER TABLE p6_relations RENAME TO p6_relations_old026;
ALTER TABLE p6_projects RENAME TO p6_projects_old026;
CREATE TABLE IF NOT EXISTS p6_projects (
    p6_project_id TEXT NOT NULL,
    file_version_id TEXT NOT NULL,
    short_name TEXT,
    name TEXT,
    data_date TIMESTAMP,
    raw_json TEXT,
    PRIMARY KEY(file_version_id,p6_project_id),
    FOREIGN KEY(file_version_id) REFERENCES file_versions(file_version_id)
);
INSERT INTO p6_projects SELECT * FROM p6_projects_old026;
CREATE TABLE IF NOT EXISTS p6_relations (
    relation_id TEXT NOT NULL,
    file_version_id TEXT NOT NULL,
    p6_project_id TEXT NOT NULL,
    pred_activity_id TEXT NOT NULL,
    succ_activity_id TEXT NOT NULL,
    rel_type TEXT,
    lag REAL,
    PRIMARY KEY(file_version_id,relation_id),
    FOREIGN KEY(file_version_id) REFERENCES file_versions(file_version_id)
);
INSERT INTO p6_relations SELECT * FROM p6_relations_old026;
CREATE TABLE IF NOT EXISTS p6_activities (
    activity_id TEXT NOT NULL,
    file_version_id TEXT NOT NULL,
    p6_project_id TEXT NOT NULL,
    wbs_id TEXT NOT NULL,
    code TEXT,
    name TEXT,
    start_date TIMESTAMP,
    finish_date TIMESTAMP,
    status_code TEXT,
    total_float REAL,
    raw_json TEXT,
    PRIMARY KEY(file_version_id,activity_id),
    FOREIGN KEY(file_version_id) REFERENCES file_versions(file_version_id)
);
INSERT INTO p6_activities SELECT * FROM p6_activities_old026;
CREATE TABLE IF NOT EXISTS p6_wbs (
    wbs_id TEXT NOT NULL,
    file_version_id TEXT NOT NULL,
    p6_project_id TEXT NOT NULL,
    parent_wbs_id TEXT,
    code TEXT,
    name TEXT,
    PRIMARY KEY(file_version_id,wbs_id),
    FOREIGN KEY(file_version_id) REFERENCES file_versions(file_version_id)
);
INSERT INTO p6_wbs SELECT * FROM p6_wbs_old026;
DROP TABLE p6_wbs_old026;
DROP TABLE p6_activities_old026;
DROP TABLE p6_relations_old026;
DROP TABLE p6_projects_old026;
CREATE INDEX idx_p6_act_proj ON p6_activities(file_version_id,p6_project_id);
CREATE INDEX idx_p6_rel_pred ON p6_relations(file_version_id,pred_activity_id);
CREATE INDEX idx_p6_rel_succ ON p6_relations(file_version_id,succ_activity_id);
COMMIT;
