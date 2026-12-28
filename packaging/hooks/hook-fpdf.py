"""Collect the LGPL library as externally replaceable Python source, not PYZ."""
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

module_collection_mode = "py"
datas = collect_data_files("fpdf") + copy_metadata("fpdf2")
