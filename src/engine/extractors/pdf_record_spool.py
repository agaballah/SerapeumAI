"""Bounded temporary staging for PDF extraction records.

The spool is used only by the mounted extraction job; no persistent alternate
store. Each record is serialized as it is captured and later iterated into the
existing SQLite transaction. No path in the input document controls it.
"""
from __future__ import annotations
import json
import shutil
import tempfile

MIB=1024*1024
MAX_DISK_VECTOR_BYTES=256*MIB
MAX_SPOOL_BYTES=512*MIB
RESERVE_BYTES=128*MIB

class PdfRecordSpool:
    def __init__(self,directory):
        free=shutil.disk_usage(directory).free
        # Account for spool, SQLite staging and journal. Preserve disk headroom.
        self.vector_budget=min(MAX_DISK_VECTOR_BYTES,max(0,(free-RESERVE_BYTES)//3))
        self._budget=min(MAX_SPOOL_BYTES,max(0,(free-RESERVE_BYTES)//2))
        self._file=tempfile.TemporaryFile(mode="w+b",dir=directory)
        self._count=0
        self._bytes=0

    def append(self,record):
        data=json.dumps(record,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")+b"\n"
        if self._bytes+len(data)>self._budget:
            raise ValueError("PDF temporary staging disk budget exceeded")
        self._file.seek(0,2)
        if self._file.write(data)!=len(data):
            raise OSError("PDF temporary staging short write")
        self._count+=1
        self._bytes+=len(data)

    def extend(self,records):
        for record in records:self.append(record)

    def __len__(self):
        return self._count

    def __iter__(self):
        self._file.flush()
        self._file.seek(0)
        count=0
        for line in self._file:
            yield json.loads(line)
            count+=1
        if count!=self._count:
            raise ValueError("PDF temporary staging record count mismatch")

    def close(self):
        self._file.close()
