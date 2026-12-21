"""Opt-in Windows source sidecar probe. Does not change or build the product."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ("https://media.githubusercontent.com/media/buildingsmart-community/"
           "Community-Sample-Test-Files/7ddf57a201f88a0c213d5322b02ed15e94a60a40/"
           "IFC%202.3.0.1%20%28IFC%202x3%29/Duplex%20Apartment/Duplex_A_20110907.ifc")
FIXTURE_SHA = "b347a2c8aa8fff6db896a4417a9c50c22ac0ccd7c5cfc22b99b8d29336c606ed"
WHEELS = {
    "0.8.5": ("97/ce/0464df6a6e6ebf71a9407337d257ac94f63eb1494800a88485e361b1640b",
              "7927921dbfd18024f44780880c37e48460bbca7476da3b0c2607e044b31521d5"),
    "0.9.0.post1": ("c5/fb/97c538b094dad06191169b0edee6fdf8fdd87d98a9cb58c85535c8cb2e0c",
                    "290acc68c564b5393785deb67818191481181eda8c409c141fd37081fb3361f0"),
}
PLUGINS = {"ifcopenshell_geometry_kernel_cgal", "ifcopenshell_geometry_kernel_cgalsimple",
           "ifcopenshell_geometry_svgfill"}

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def download(url, target, expected):
    with urlopen(url, timeout=35) as response, target.open("xb") as output:
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
    assert digest(target) == expected, target.name

def provision(work, version):
    prefix, sha = WHEELS[version]
    name = f"ifcopenshell-{version}-py312-none-win_amd64.whl"
    wheel = work / name
    download(f"https://files.pythonhosted.org/packages/{prefix}/{name}", wheel, sha)
    target = work / version
    dependencies = ["numpy==2.5.5", "shapely==2.2.0", "isodate==0.7.2", "lark==1.3.1",
                    "python-dateutil==4.0.0", "typing-extensions==4.16.0", "tzdata==2026.6"]
    if version != "0.8.5":
        dependencies += ["pyparsing==3.3.2"]
    subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                    "--only-binary=:all:", "--no-deps", "--target", str(target),
                    str(wheel), *dependencies], check=True, timeout=240)
    return target

def plugin_name(path):
    return path.stem.casefold().removeprefix("lib")

def remove_candidate_plugins(candidate, hold):
    hold.mkdir()
    matched = [p for p in candidate.rglob("*.dll") if plugin_name(p) in PLUGINS]
    assert {plugin_name(p) for p in matched} == PLUGINS, (
        [str(x.relative_to(candidate)) for x in candidate.rglob("*.dll")])
    manifest = {str(p.relative_to(candidate)): digest(p) for p in matched}
    assert len(matched) == len(PLUGINS), manifest
    for path in matched:
        path.rename(hold / path.name)
    assert not [p for p in candidate.rglob("*.dll") if plugin_name(p) in PLUGINS]
    return manifest

def gold(source):
    identities = {k: (t.decode(), g.decode()) for k, t, g in re.findall(
        rb"(?im)^[ \t]*#(\d+)\s*=\s*(IFCDOOR|IFCWINDOW|IFCWALLSTANDARDCASE)\s*\(\s*'([^']+)'", source)}
    levels = dict(re.findall(rb"(?im)^[ \t]*#(\d+)\s*=\s*IFCBUILDINGSTOREY\s*\(\s*'([^']+)'", source))
    expected = {}
    for children, parent in re.findall(
            rb"(?ims)^[ \t]*#\d+\s*=\s*IFCRELCONTAINEDINSPATIALSTRUCTURE\s*\([^;]*,\s*\(([\s#0-9,]+)\)\s*,\s*#(\d+)\s*\)\s*;", source):
        if parent in levels:
            for child in re.findall(rb"#(\d+)", children):
                if child in identities:
                    kind, guid = identities[child]
                    assert guid not in expected
                    expected[guid] = kind, levels[parent].decode()
    assert Counter(k for k, _ in expected.values()) == {"IFCDOOR": 14, "IFCWINDOW": 24, "IFCWALLSTANDARDCASE": 56}
    assert len({level for _, level in expected.values()}) == 4
    return expected

def run_sidecar(target, version, fixture, out):
    # -I ignores developer/user Python settings. Insert only the selected private
    # test package directory and app source; the actual sidecar remains unchanged.
    command = ("import pathlib,runpy,sys;"
               "sys.path[:0]=sys.argv[1:3];"
               "import ifcopenshell;"
               "assert pathlib.Path(ifcopenshell.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve());"
               "sys.argv=sys.argv[3:];runpy.run_path(sys.argv[0],run_name='__main__')")
    run = subprocess.run([sys.executable, "-I", "-B", "-c", command, str(target), str(ROOT),
                          str(ROOT / "scripts/read_ifc.py"), str(fixture), str(out)],
                         env={**os.environ, "PYTHONNOUSERSITE": "1"}, cwd=out.parent,
                         check=True, timeout=60)
    result = json.loads(out.read_text(encoding="utf-8"))
    assert run.returncode == 0 and result["success"], result["diagnostics"]
    assert result["metadata"]["ifc_schema"] == "IFC2X3", result["metadata"]
    assert result["metadata"]["quantity_status"] == "RAW_SOURCE_NOT_VALIDATED"
    assert result["metadata"]["ifc_reader_version"] == version, result["metadata"]
    return result["records"]

def verify(records, expected):
    seen = {}
    for row in records:
        if row["type"] != "ifc_element_metadata":
            continue
        d = row["data"]
        if d["EntityType"].upper() not in {"IFCDOOR", "IFCWINDOW", "IFCWALLSTANDARDCASE"}:
            continue
        key = d["ElementId"]
        pair = d["EntityType"].upper(), d["SpatialContainerId"]
        assert seen.setdefault(key, pair) == pair
    assert seen == expected
    assert len(records) == 2540

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", required=True, type=Path)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    report = {"platform": sys.platform, "status": "failed", "scope": "IFC2X3 sidecar only"}
    try:
        assert sys.platform == "win32", "Windows candidate probe"
        fixture = work / "duplex.ifc"
        download(FIXTURE, fixture, FIXTURE_SHA)
        expected = gold(fixture.read_bytes())
        baseline = provision(work, "0.8.5")
        candidate = provision(work, "0.9.0.post1")
        report["removed_dlls"] = remove_candidate_plugins(candidate, work / "held-plugins")
        records = []
        for target, version in ((baseline, "0.8.5"), (candidate, "0.9.0.post1")):
            data = run_sidecar(target, version, fixture, work / f"{version}.json")
            verify(data, expected)
            records.append(Counter(json.dumps(row, sort_keys=True, ensure_ascii=False) for row in data))
        assert records[0] == records[1], {
            "baseline_only": sum((records[0] - records[1]).values()),
            "candidate_only": sum((records[1] - records[0]).values()),
        }
        assert digest(fixture) == FIXTURE_SHA
        report.update(status="passed", records=2540, exact_ids=94, storeys=4,
                      fixture_sha256=FIXTURE_SHA, wheel_sha256={k: v[1] for k,v in WHEELS.items()})
        print(json.dumps(report, indent=2))
    except Exception as exc:
        report["error"] = str(exc)
        raise
    finally:
        (work / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
