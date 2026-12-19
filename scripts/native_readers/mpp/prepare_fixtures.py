"""Public MPXJ generated MPP/MSPDI authoring pairs; no private files."""
import sys,hashlib,urllib.request
from pathlib import Path
ROOT=Path(sys.argv[1])
ROOT.mkdir(parents=True,exist_ok=True)
BASE="https://raw.githubusercontent.com/joniles/mpxj/f94c3de33bcbb7cb69bc3c18b7e93d418cc85c53/junit/data/generated/"
PINS={
"task-links":("5024805bc5e23ca6a61e5b87ef10d4d00f0f005a","52e4e10c4a3988e5a7375b642e5953003685dcf3"),
"calendar-calendars":("a7dfc8a3c8b8f0e4814f36c6dd249106997e2abd","c176962faec4667697541205270ae55af431fb5b"),
"task-durations":("8b4d0bf507bebff1c5511cee74be5decddbef63f","0385343a693e939fa30e9d17198ba0dbe231a543")}
for name,pins in PINS.items():
    for index,(suffix,ext) in enumerate((("-project2019-mpp14.mpp",".mpp"),("-project2019-mspdi.xml",".xml"))):
        url=BASE+name+"/"+name+suffix
        data=urllib.request.urlopen(url,timeout=120).read()
        assert hashlib.sha1(("blob "+str(len(data))+"\0").encode()+data).hexdigest()==pins[index]
        (ROOT/(name+ext)).write_bytes(data)
        print("PINNED_MPP_FIXTURE",name+ext,hashlib.sha256(data).hexdigest())

# Same published authoring case saved in a distinct binary format version.
name="task-links-project2019-mpp12.mpp"
data=urllib.request.urlopen(BASE+"task-links/"+name,timeout=120).read()
assert hashlib.sha1(("blob "+str(len(data))+"\0").encode()+data).hexdigest()=="1cc610f3dd9c029b35885b9e9843b96da938eb8e"
(ROOT/"task-links-modern-variant.mpp").write_bytes(data)
